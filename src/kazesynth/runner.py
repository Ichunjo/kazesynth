"""
Runs one task: an encode (worker piped into an encoder) or a mux (mkvmerge).
The supervisor creates the pipe between the two children, so frame data never passes through this process.
"""

import asyncio
import codecs
import contextlib
import os
import re
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Literal, NamedTuple

from kazesynth_worker.protocol import Command, DoneEvent, ErrorEvent, EventType, ExitCode, decode_line

from .adapters import Adapter, EncoderProgress, mkvmerge
from .types import StrOrBytesPath
from .workerio import WorkerError, check_hello, child_process_flags, reap, script_arg_options

type RunEvent = Progress | MuxProgress | LogLine

LINE_LIMIT = 4 << 20
LINE_SPLIT = re.compile(r"[\r\n]")
WORKER_EXIT_GRACE = 10.0
KEPT_LINES = 15


class Progress(NamedTuple):
    """
    The progress of an encode.
    ``frame`` counts encoded frames when the encoder reports them, else frames sent to it.
    ``fps`` leaves out the time spent paused.
    """

    frame: int
    total: int
    fps: float
    encoder: EncoderProgress | None

    @property
    def eta(self) -> str | None:
        left = max(self.total - self.frame, 0)
        if left and self.fps <= 0:
            return None
        seconds = round(left / self.fps) if left else 0
        return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


class MuxProgress(NamedTuple):
    percent: int


class LogLine(NamedTuple):
    source: Literal["worker", "encoder", "muxer"]
    text: str


class EncodeSpec(NamedTuple):
    python: Path
    worker: Path
    script: Path
    node: int
    adapter: Adapter
    encoder_command: Sequence[str]
    expected_frames: int
    """The frames of the whole clip."""
    script_args: Mapping[str, str] = {}
    start: int = 0
    """The first frame to encode. A continued encode starts after frame 0."""
    end: int | None = None
    """The frame after the last one to encode, for a patch. None is the end of the clip."""
    progress: tuple[int, int] | None = None
    """
    The frames that progress counts before this run, and in all.
    None is ``(start, expected_frames)``: a continued encode counts from frame 0 of the clip.
    """

    @property
    def frames_to_encode(self) -> int:
        return (self.expected_frames if self.end is None else self.end) - self.start

    def worker_command(self) -> list[StrOrBytesPath]:
        start = ["--start", str(self.start)] if self.start else []
        end = ["--end", str(self.end)] if self.end is not None else []
        return [
            self.python,
            self.worker,
            "render",
            self.script,
            "--node",
            str(self.node),
            "--format",
            str(self.adapter.input_format),
            "--supervised",
            *start,
            *end,
            *script_arg_options(self.script_args),
        ]


class Status(StrEnum):
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class EncodeResult(NamedTuple):
    status: Status
    worker_exit: int
    encoder_exit: int
    frames_written: int
    expected_frames: int
    seconds: float
    reason: str | None = None


class ActiveTime:
    """
    The seconds spent running since ``start``, without the time spent paused.
    Each method takes the current time, so tests can give their own.
    """

    def __init__(self) -> None:
        self._started: float | None = None
        self._paused_at: float | None = None
        self._paused_total = 0.0

    def start(self, now: float) -> None:
        self._started = now

    def pause(self, now: float) -> None:
        if self._paused_at is None:
            self._paused_at = now

    def resume(self, now: float) -> None:
        if self._paused_at is not None:
            self._paused_total += self._paused_since_start(now)
            self._paused_at = None

    def seconds(self, now: float) -> float:
        if self._started is None:
            return 0.0
        paused = self._paused_total + self._paused_since_start(now)
        return max(now - self._started - paused, 0.0)

    def _paused_since_start(self, now: float) -> float:
        if self._paused_at is None or self._started is None:
            return 0.0
        return now - max(self._paused_at, self._started)


class EncodeRun:
    def __init__(self, spec: EncodeSpec, on_event: Callable[[RunEvent], None]) -> None:
        self.spec = spec
        self._on_event = on_event
        self._worker: asyncio.subprocess.Process | None = None
        self._encoder: asyncio.subprocess.Process | None = None
        self._stop_requested = False
        self._paused = False
        self._failure: str | None = None
        self._saw_hello = False
        self._done: DoneEvent | None = None
        self._error: ErrorEvent | None = None
        self._frames_seen = 0
        self._encoder_progress: EncoderProgress | None = None
        self._encoder_tail = deque[str](maxlen=KEPT_LINES)
        self._active_time = ActiveTime()

    # Control
    async def pause(self) -> None:
        """Pause now, or as soon as the worker starts if it is not running yet."""
        self._paused = True
        self._active_time.pause(time.monotonic())
        await self._send(Command.PAUSE)

    async def resume(self) -> None:
        self._paused = False
        self._active_time.resume(time.monotonic())
        await self._send(Command.RESUME)

    async def stop(self) -> None:
        """
        Cancel the task: kill the worker and the encoder at once.
        The unfinished output stays on disk. A retry encodes it again.
        """
        self._stop_requested = True
        self._kill()

    # Running
    async def run(self) -> EncodeResult:
        started = time.monotonic()
        worker, encoder = await self._start_processes()
        if self._stop_requested:
            # stop() came while the processes were starting, so it had nothing to kill.
            await self._kill_all()
        elif self._paused:
            await self._send(Command.PAUSE)

        assert worker.stderr is not None
        assert encoder.stderr is not None
        assert encoder.stdout is not None

        try:
            # If a reader fails, the group cancels the body at once. Otherwise its pipe
            # would fill up and block the worker, and the encoder would wait forever.
            async with asyncio.TaskGroup() as readers:
                readers.create_task(self._read_worker(worker.stderr))
                readers.create_task(self._read_encoder(encoder.stderr))
                readers.create_task(self._read_encoder(encoder.stdout))
                encoder_exit = await encoder.wait()

                # The encoder is gone. A healthy worker has already finished, or it gets
                # a broken pipe on its next write. A paused or stuck worker does not.
                try:
                    async with asyncio.timeout(WORKER_EXIT_GRACE):
                        worker_exit = await worker.wait()
                except TimeoutError:
                    self._failure = self._failure or "The worker did not exit after the encoder stopped"
                    await self._kill_all()
                    worker_exit = await worker.wait()
        except BaseException:
            await self._reap_all()
            raise

        return self._result(worker_exit, encoder_exit, time.monotonic() - started)

    async def _start_processes(self) -> tuple[asyncio.subprocess.Process, asyncio.subprocess.Process]:
        read_fd, write_fd = os.pipe()

        try:
            worker = self._worker = await asyncio.create_subprocess_exec(
                *self.spec.worker_command(),
                stdin=asyncio.subprocess.PIPE,
                stdout=write_fd,
                stderr=asyncio.subprocess.PIPE,
                limit=LINE_LIMIT,
                **child_process_flags(),
            )
            try:
                encoder = self._encoder = await asyncio.create_subprocess_exec(
                    *self.spec.encoder_command,
                    stdin=read_fd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    **child_process_flags(),
                )
            except BaseException:
                await self._reap_all()
                raise
        finally:
            # The children have their own copies now. If we kept ours, the encoder
            # would never see end-of-file.
            os.close(read_fd)
            os.close(write_fd)
        return worker, encoder

    # Reading
    async def _read_worker(self, stream: asyncio.StreamReader) -> None:
        while True:
            try:
                raw = await stream.readline()
            except ValueError:
                self._emit(LogLine("worker", "<line too long, skipped>"))
                continue
            if not raw:
                return
            await self._handle_worker_line(raw.decode("utf-8", errors="replace").rstrip("\r\n"))

    async def _handle_worker_line(self, line: str) -> None:
        if (event := decode_line(line)) is None:
            if line.strip():
                self._emit(LogLine("worker", line))
            return

        if not self._saw_hello:
            self._saw_hello = True
            try:
                check_hello(event)
            except WorkerError as error:
                await self._fail(str(error))
            return

        match event["type"]:
            case EventType.ERROR:
                self._error = event
                self._emit(LogLine("worker", f"error: {event['message']}"))
            case EventType.START:
                self._active_time.start(time.monotonic())
                if event["total_frames"] != self.spec.frames_to_encode:
                    await self._fail(
                        f"The script now has {self.spec.start + event['total_frames']} frames, but the job expects "
                        f"{self.spec.expected_frames}. Probe the script again."
                    )
            case EventType.PROGRESS:
                self._frames_seen = event["frame"]
                # Once the encoder reports progress, its lines drive the updates.
                if self._encoder_progress is None:
                    self._emit_progress()
            case EventType.DONE:
                self._done = event
            case _:
                ...

    async def _read_encoder(self, stream: asyncio.StreamReader) -> None:
        await read_lines(stream, self._handle_encoder_line)

    def _handle_encoder_line(self, line: str) -> None:
        progress = self.spec.adapter.parse_line(line)
        if progress is not None:
            self._encoder_progress = progress
            self._emit_progress()
            return
        self._encoder_tail.append(line)
        self._emit(LogLine("encoder", line))

    # Helpers

    def _emit(self, event: RunEvent) -> None:
        self._on_event(event)

    def _emit_progress(self) -> None:
        encoder = self._encoder_progress
        done = encoder.frame if encoder is not None else self._frames_seen
        seconds = self._active_time.seconds(time.monotonic())
        fps = done / seconds if seconds > 0 else 0.0
        counted, total = self.spec.progress or (self.spec.start, self.spec.expected_frames)
        self._emit(Progress(frame=counted + done, total=total, fps=fps, encoder=encoder))

    async def _send(self, command: Command) -> None:
        worker = self._worker
        if worker is None or worker.returncode is not None or worker.stdin is None:
            return
        try:
            worker.stdin.write(f"{command}\n".encode("ascii"))
            await worker.stdin.drain()
        except OSError:
            pass

    async def _fail(self, reason: str) -> None:
        self._failure = self._failure or reason
        await self._kill_all()

    def _kill(self) -> None:
        for process in (self._worker, self._encoder):
            if process is not None and process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()

    async def _kill_all(self) -> None:
        """Kill the processes and wait until they exit. The readers read the rest of their pipes."""
        self._kill()
        for process in (self._worker, self._encoder):
            if process is not None:
                await process.wait()

    async def _reap_all(self) -> None:
        """Kill the processes and wait until their pipes close. Only call it when no reader runs."""
        self._kill()
        for process in (self._worker, self._encoder):
            if process is not None:
                await reap(process)

    def _result(self, worker_exit: int, encoder_exit: int, seconds: float) -> EncodeResult:
        written = self._done["frames"] if self._done is not None else self._frames_seen
        expected = self.spec.frames_to_encode

        def result(status: Status, reason: str | None = None) -> EncodeResult:
            return EncodeResult(status, worker_exit, encoder_exit, written, expected, seconds, reason)

        if self._stop_requested:
            return result(Status.CANCELLED, "Stopped by the user")
        if self._failure is not None:
            return result(Status.FAILED, self._failure)
        if worker_exit == ExitCode.BROKEN_PIPE:
            return result(Status.FAILED, f"The encoder stopped early (exit code {encoder_exit}).\n{self._tail()}")
        if worker_exit != ExitCode.OK:
            message = self._error["message"] if self._error else None
            return result(Status.FAILED, message or f"The worker failed with exit code {worker_exit}")
        if encoder_exit != 0:
            return result(Status.FAILED, f"The encoder failed with exit code {encoder_exit}.\n{self._tail()}")
        if self._done is None or written != expected:
            return result(Status.FAILED, f"Only {written} of {expected} frames were written")
        return result(Status.DONE)

    def _tail(self) -> str:
        return "\n".join(self._encoder_tail)


class MuxResult(NamedTuple):
    status: Status
    exit_code: int
    seconds: float
    reason: str | None = None


class MuxRun:
    """One running mkvmerge. Create it, then ``await run()``. ``stop`` kills it."""

    def __init__(self, command: Sequence[str], on_event: Callable[[RunEvent], None]) -> None:
        self.command = command
        self._on_event = on_event
        self._process: asyncio.subprocess.Process | None = None
        self._stop_requested = False
        self._tail: deque[str] = deque(maxlen=KEPT_LINES)

    async def stop(self) -> None:
        self._stop_requested = True
        if self._process is not None and self._process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self._process.kill()

    async def run(self) -> MuxResult:
        started = time.monotonic()
        self._process = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **child_process_flags(),
        )
        assert self._process.stdout is not None
        if self._stop_requested:
            await self.stop()
        try:
            await read_lines(self._process.stdout, self._handle_line)
            exit_code = await self._process.wait()
        except BaseException:
            await self.stop()
            await reap(self._process)
            raise

        seconds = time.monotonic() - started
        if self._stop_requested:
            return MuxResult(Status.CANCELLED, exit_code, seconds, "Stopped by the user")
        if exit_code not in mkvmerge.SUCCESS_EXIT_CODES:
            tail = "\n".join(self._tail)
            return MuxResult(Status.FAILED, exit_code, seconds, f"mkvmerge failed with exit code {exit_code}.\n{tail}")
        return MuxResult(Status.DONE, exit_code, seconds)

    def _handle_line(self, line: str) -> None:
        percent = mkvmerge.parse_progress(line)
        if percent is not None:
            self._on_event(MuxProgress(percent))
            return
        message = mkvmerge.clean_message(line)
        self._tail.append(message)
        self._on_event(LogLine("muxer", message))


async def read_lines(stream: asyncio.StreamReader, on_line: Callable[[str], None]) -> None:
    r"""
    Call ``on_line`` for each non-empty line.

    Encoders redraw progress with ``\r``, so ``\r`` and ``\n`` both end a line.
    """
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending = ""
    while chunk := await stream.read(65536):
        pending += decoder.decode(chunk)
        *lines, pending = LINE_SPLIT.split(pending)
        for line in lines:
            if line.strip():
                on_line(line.rstrip())
    pending += decoder.decode(b"", final=True)
    if pending.strip():
        on_line(pending.rstrip())

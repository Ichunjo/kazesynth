"""
Talks to the process that runs jobs, and starts it in the background when needed.

``RemoteScheduler`` has the method names of ``Scheduler``, but each call is a request.
"""

import asyncio
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final, Literal, Protocol, Self, overload

from .control import (
    CONTROL_VERSION,
    HOST,
    LINE_LIMIT,
    ControlEvent,
    ControlInfo,
    Message,
    ShutdownChanged,
    decode,
    encode,
    event_from_dict,
    read_info,
)
from .exception import DaemonError
from .jobfile import spec_to_json
from .model import FrameRange, JobSpec, OnFailure, Shutdown, State
from .paths import Paths
from .scheduler import JobChanged, JobPaused

CONNECT_TIMEOUT: Final = 5.0
START_TIMEOUT: Final = 15.0

LOST: Final = "Lost the connection to the Kazé process that runs jobs."
NOT_CONNECTED: Final = "Not connected to the Kazé process that runs jobs."


class StartedProcess(Protocol):
    """What ``connect`` needs from a started process: ``subprocess.Popen`` fits."""

    def poll(self) -> int | None: ...


type DaemonStarter = Callable[[Paths], StartedProcess]


def start_daemon(paths: Paths) -> subprocess.Popen[bytes]:
    """
    Start ``kaze daemon`` in the background. It outlives the terminal and this process.
    """
    paths.data.mkdir(parents=True, exist_ok=True)
    paths.daemon_log.parent.mkdir(parents=True, exist_ok=True)

    with paths.daemon_log.open("ab") as log:
        return subprocess.Popen(
            [sys.executable, "-m", "kazesynth", "daemon"],
            cwd=paths.data,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
            **(
                {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
                if sys.platform == "win32"
                else {"start_new_session": True}
            ),
        )


def _log_tail(path: Path, lines: int = 15) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "(no log)"
    return "\n".join(text.splitlines()[-lines:])


async def _receive(reader: asyncio.StreamReader) -> Message | None:
    """The next message, or None when the connection closed or broke."""
    try:
        line = await reader.readline()
        return decode(line) if line else None
    except OSError, ValueError:
        return None


class RemoteScheduler:
    """
    A connection to the process that runs jobs.

    Requests raise ``ValueError`` when that process refuses them, and ``DaemonError`` when there is no connection.
    ``async with`` does not connect: call ``connect`` inside the block, and again after a lost connection.
    """

    def __init__(
        self,
        paths: Paths,
        *,
        on_event: Callable[[ControlEvent], None] | None = None,
        start_daemon: DaemonStarter = start_daemon,
    ) -> None:
        self._paths = paths
        self._on_event = on_event
        self._start_daemon = start_daemon
        self._info: ControlInfo | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 0
        self._active: set[int] = set()
        self._paused: set[int] = set()
        self._shutdown = Shutdown.OFF

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    @property
    def info(self) -> ControlInfo | None:
        """The process this client is connected to, or None."""
        return self._info

    @property
    def active_count(self) -> int:
        return len(self._active)

    @property
    def shutdown_when_done(self) -> bool:
        """True when the process shuts the computer down once its jobs are done."""
        return self._shutdown is Shutdown.ARMED

    def is_active(self, job_id: int) -> bool:
        return job_id in self._active

    def is_paused(self, job_id: int) -> bool:
        return job_id in self._paused

    # Connection
    @overload
    async def connect(self, *, start: Literal[True]) -> ControlInfo: ...
    @overload
    async def connect(self, *, start: Literal[False]) -> ControlInfo | None: ...
    async def connect(self, *, start: bool) -> ControlInfo | None:
        """
        Connect to the process that runs jobs.
        With ``start``, start one if none runs.

        Returns once the events that describe the running jobs have arrived, so ``is_active`` and the others are right.
        Returns None when nothing runs and ``start`` is False.
        Raises DaemonError when the process cannot be started or reached, or runs another version of Kazé.
        """
        if (info := await self._try_open()) is not None:
            return info
        if not start:
            return None

        process = self._start_daemon(self._paths)
        deadline = time.monotonic() + START_TIMEOUT

        while True:
            exited = process.poll() is not None
            if (info := await self._try_open()) is not None:
                return info

            log = self._paths.daemon_log
            if exited:
                # Another process may hold the lock (`kaze run` that just finished, for example).
                raise DaemonError(f"The background process stopped at start. From {log}:\n{_log_tail(log)}")
            if time.monotonic() > deadline:
                raise DaemonError(f"The background process did not answer in time. See {log}")
            await asyncio.sleep(0.1)

    async def wait_closed(self) -> None:
        """Return when the connection closes. Raises the error of a bug in ``on_event``."""
        if self._read_task is not None:
            await self._read_task

    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
        await self.wait_closed()

    # Requests (the same names as Scheduler)
    async def add_job(self, spec: JobSpec, queue: str = "default") -> int:
        return int(await self._request("add_job", spec=spec_to_json(spec), queue=queue))

    async def replace_job(self, job_id: int, spec: JobSpec, queue: str) -> None:
        await self._request("replace_job", job_id=job_id, spec=spec_to_json(spec), queue=queue)

    async def remove_job(self, job_id: int) -> None:
        await self._request("remove_job", job_id=job_id)

    async def retry_job(self, job_id: int) -> None:
        await self._request("retry_job", job_id=job_id)

    async def continue_job(self, job_id: int) -> None:
        await self._request("continue_job", job_id=job_id)

    async def patch_job(self, job_id: int, ranges: Sequence[FrameRange]) -> None:
        await self._request("patch_job", job_id=job_id, ranges=[list(frames) for frames in ranges])

    async def cancel_job(self, job_id: int) -> None:
        await self._request("cancel_job", job_id=job_id)

    async def pause_job(self, job_id: int) -> None:
        await self._request("pause_job", job_id=job_id)

    async def resume_job(self, job_id: int) -> None:
        await self._request("resume_job", job_id=job_id)

    async def set_queue_paused(self, name: str, *, paused: bool) -> None:
        await self._request("set_queue_paused", name=name, paused=paused)

    async def update_queue(
        self,
        name: str,
        *,
        concurrency: int | None = None,
        on_failure: OnFailure | None = None,
    ) -> None:
        await self._request("update_queue", name=name, concurrency=concurrency, on_failure=on_failure)

    async def set_shutdown_when_done(self, *, enabled: bool) -> None:
        """Make the process shut the computer down once its jobs are done, or not."""
        await self._request("set_shutdown_when_done", enabled=enabled)

    async def reload_settings(self) -> None:
        """Make the process read ``settings.toml`` again."""
        await self._request("reload_settings")

    async def stop(self) -> None:
        """Stop the process that runs jobs. Returns once it has cancelled its running jobs."""
        await self._request("stop")
        await self.wait_closed()

    # Private
    async def _try_open(self) -> ControlInfo | None:
        """Connect to the process in the connection file. None if it does not answer."""
        info = read_info(self._paths.daemon_file)
        if info is None:
            return None

        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                reader, writer = await asyncio.open_connection(HOST, info.port, limit=LINE_LIMIT)
        except OSError:  # a file left by a crash, or the process is exiting
            return None

        try:
            if info.version != CONTROL_VERSION:
                raise DaemonError(
                    f"Another version of Kazé is running jobs (pid {info.pid}). It exits by itself when "
                    "nothing is left to run. To stop it now, end that process: its jobs resume at the next start."
                )
            writer.write(encode({"op": "hello", "token": info.token, "version": CONTROL_VERSION}))
            async with asyncio.timeout(CONNECT_TIMEOUT):
                reply = await _receive(reader)
            if reply is None:
                writer.close()
                return None
            if "error" in reply:
                raise DaemonError(str(reply["error"]))
        except BaseException:
            writer.close()
            raise

        self._info = info
        self._writer = writer
        self._read_task = asyncio.create_task(self._read(reader, writer), name="kaze-control")
        try:
            # The reply comes after the replay, so the state of the running jobs is known when connect returns.
            await self._request("ping")
        except DaemonError:
            await self._read_task  # raises a bug in on_event; returns at once if the connection only closed
            return None
        return info

    async def _read(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while (message := await _receive(reader)) is not None:
                if "reply" in message:
                    self._settle(message)
                elif "event" in message:
                    self._apply(event_from_dict(message["event"]))
        finally:
            writer.close()
            self._info = None
            self._writer = None
            self._active.clear()
            self._paused.clear()
            self._shutdown = Shutdown.OFF
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(DaemonError(LOST))
            self._pending.clear()

    def _settle(self, message: Message) -> None:
        future = self._pending.pop(message["reply"], None)
        if future is None or future.done():
            return
        if "error" in message:
            future.set_exception(ValueError(str(message["error"])))
        else:
            future.set_result(message.get("value"))

    def _apply(self, event: ControlEvent) -> None:
        match event:
            case JobChanged(job_id=job_id, state=State.RUNNING):
                self._active.add(job_id)
            case JobChanged(job_id=job_id):
                self._active.discard(job_id)
                self._paused.discard(job_id)
            case JobPaused(job_id=job_id, paused=True):
                self._paused.add(job_id)
            case JobPaused(job_id=job_id):
                self._paused.discard(job_id)
            case ShutdownChanged(state=state):
                self._shutdown = state
            case _:
                pass

        if self._on_event:
            self._on_event(event)

    async def _request(self, op: str, **fields: Any) -> Any:
        writer = self._writer
        if writer is None:
            raise DaemonError(NOT_CONNECTED)

        self._next_id += 1
        future = asyncio.get_running_loop().create_future()
        self._pending[self._next_id] = future
        writer.write(encode({"id": self._next_id, "op": op, **fields}))
        return await future

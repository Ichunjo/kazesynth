import asyncio
import contextlib
import shutil
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple, TextIO

from kazesynth_worker.protocol import NodeInfo, VideoNodeInfo

from . import continuation, envs, patching
from .adapters import ADAPTERS, Adapter, mkvmerge
from .annexb import Codec
from .config import Settings
from .exception import TaskFailedError
from .model import FrameRange, JobRecord, JobSpec, OnDone, OnFailure, QueueRecord, State, TaskKind, TrackSpec
from .paths import Paths
from .runner import EncodeResult, EncodeRun, EncodeSpec, LogLine, MuxRun, RunEvent, Status
from .store import Store
from .workerio import WorkerError, find_output, format_command, probe

CLOSED_REASON = "Stopped because Kazé was closed"
"""The reason saved for a job and its task when the scheduler is stopped."""
STOPPED = frozenset({State.CANCELLED, State.FAILED})
"""In a pending job, a video task in one of these states continues from its partial output."""

# Events


class JobChanged(NamedTuple):
    job_id: int
    state: State
    reason: str | None = None


class TaskChanged(NamedTuple):
    job_id: int
    index: int
    state: State
    reason: str | None = None


class TaskOutput(NamedTuple):
    """Progress or a log line from a running task."""

    job_id: int
    index: int
    event: RunEvent


class QueueChanged(NamedTuple):
    queue: QueueRecord


class JobPaused(NamedTuple):
    """A running job was paused or resumed. Only the scheduler knows this; the store does not."""

    job_id: int
    paused: bool


SchedulerEvent = JobChanged | TaskChanged | TaskOutput | QueueChanged | JobPaused


# Task planning
class PlannedTask(NamedTuple):
    kind: TaskKind
    track: int | None
    label: str
    output: Path
    """The file the task writes. A retry skips a done task when this file exists."""


def plan_tasks(spec: JobSpec, adapters: Mapping[str, Adapter]) -> list[PlannedTask]:
    audio: list[PlannedTask] = []
    video: list[PlannedTask] = []
    for index, track in enumerate(spec.tracks):
        is_video = adapters[track.encoder.tool].is_video
        task = PlannedTask(
            kind=TaskKind.VIDEO if is_video else TaskKind.AUDIO,
            track=index,
            label=f"node {track.node} -> {track.encoder.tool} ({track.output.name})",
            output=track.output,
        )
        (video if is_video else audio).append(task)
    mux = [PlannedTask(TaskKind.MUX, None, f"mux -> {spec.mux.output.name}", spec.mux.output)] if spec.mux else []
    return audio + video + mux


# Scheduler


@dataclass(slots=True)
class _ActiveJob:
    job: JobRecord
    run: EncodeRun | MuxRun | None = None
    cancelled: bool = False
    paused: bool = False
    task: asyncio.Task[None] | None = field(default=None, repr=False)


class Scheduler:
    def __init__(
        self,
        store: Store,
        settings: Settings,
        paths: Paths,
        worker: Path,
        *,
        adapters: Mapping[str, Adapter] = ADAPTERS,
        on_event: Callable[[SchedulerEvent], None] | None = None,
        poll_interval: float = 5.0,
    ) -> None:
        self._store = store
        self._settings = settings
        self._paths = paths
        self._worker = worker
        self._adapters = adapters
        self._on_event = on_event or (lambda _: None)
        self._active: dict[int, _ActiveJob] = {}
        self._poll_interval = poll_interval
        """Also look at the store this often, for jobs added by another process (`kaze add`)."""
        self._wake = asyncio.Event()

    @property
    def active_count(self) -> int:
        return len(self._active)

    # Public API
    def add_job(self, spec: JobSpec, queue: str = "default") -> int:
        self._ensure_queue(queue)
        job_id = self._store.add_job(queue, spec, self._task_rows(spec))
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()
        return job_id

    def replace_job(self, job_id: int, spec: JobSpec, queue: str) -> None:
        """Replace a job that is not running. It becomes pending and all its tasks run again."""
        if job_id in self._active:
            raise ValueError(f"Job {job_id} is running; cancel it before editing")
        if self._store.get_job(job_id) is None:
            raise ValueError(f"Job {job_id} does not exist")
        self._ensure_queue(queue)
        self._store.update_job(job_id, queue, spec, self._task_rows(spec))
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    def remove_job(self, job_id: int) -> None:
        """Remove a job that is not running, with its logs. Encoded files are kept."""
        if job_id in self._active:
            raise ValueError(f"Job {job_id} is running; cancel it before removing it")
        self._store.delete_job(job_id)
        shutil.rmtree(self._paths.job_logs(job_id), ignore_errors=True)

    def retry_job(self, job_id: int) -> None:
        job = self._store.get_job(job_id)
        if job is None or job.state not in {State.FAILED, State.CANCELLED}:
            raise ValueError(f"Job {job_id} is not failed or cancelled")
        self._store.reset_for_retry(job_id)
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    def continue_job(self, job_id: int) -> None:
        """Like ``retry_job``, but a stopped video encode continues from its partial output."""
        job = self._store.get_job(job_id)
        if job is None or job.state not in {State.FAILED, State.CANCELLED}:
            raise ValueError(f"Job {job_id} is not failed or cancelled")

        for record, task in zip(self._store.tasks(job_id), plan_tasks(job.spec, self._adapters), strict=True):
            if task.kind is not TaskKind.VIDEO or task.track is None or record.state not in STOPPED:
                continue

            track = job.spec.tracks[task.track]
            adapter = self._adapters[track.encoder.tool]
            problem = adapter.continue_problem(track.encoder.options, track.encoder.extra_args)
            if problem is not None:
                raise ValueError(f"Job {job_id} cannot continue: {problem}. Retry it instead")

        self._store.reset_for_continue(job_id)
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    def patch_job(self, job_id: int, ranges: Sequence[FrameRange]) -> None:
        """Encode ``ranges`` of the videos of a finished job again, then mux it again. Done audio is kept."""
        patching.check_ranges(ranges)
        job = self._store.get_job(job_id)

        if job is None or job_id in self._active or job.state not in {State.DONE, *STOPPED}:
            raise ValueError(f"Job {job_id} is not done, failed or cancelled")

        video: list[int] = []
        for record, task in zip(self._store.tasks(job_id), plan_tasks(job.spec, self._adapters), strict=True):
            if task.kind is not TaskKind.VIDEO or task.track is None:
                continue

            track = job.spec.tracks[task.track]
            adapter = self._adapters[track.encoder.tool]
            if (problem := adapter.continue_problem(track.encoder.options, track.encoder.extra_args)) is not None:
                raise ValueError(f"Job {job_id} cannot be patched: {problem}")
            if record.state != State.DONE and not record.patch:
                raise ValueError(f"Job {job_id} cannot be patched: its video is not encoded yet. Retry or continue it")
            if not track.output.exists():
                raise ValueError(
                    f"Job {job_id} cannot be patched: {track.output} does not exist. "
                    "The mux deletes it when keep_intermediates is false"
                )
            video.append(record.index)

        if not video:
            raise ValueError(f"Job {job_id} has no video to patch")
        self._store.reset_for_patch(job_id, video, ranges)
        self._on_event(JobChanged(job_id, State.PENDING))
        self._wake.set()

    async def cancel_job(self, job_id: int) -> None:
        active = self._active.get(job_id)
        if active is not None:
            active.cancelled = True
            if active.run is not None:
                await active.run.stop()
            elif active.task is not None:
                # Validating or probing: cancelling the task kills that worker.
                active.task.cancel()
            return
        job = self._store.get_job(job_id)
        if job is not None and job.state == State.PENDING:
            self._store.set_job_state(job_id, State.CANCELLED)
            self._on_event(JobChanged(job_id, State.CANCELLED))

    async def pause_job(self, job_id: int) -> None:
        """Pause the running encode of a job. A mux cannot pause; it is short."""
        active = self._active.get(job_id)
        if active is not None:
            active.paused = True
            if isinstance(active.run, EncodeRun):
                await active.run.pause()
            self._on_event(JobPaused(job_id, paused=True))

    async def resume_job(self, job_id: int) -> None:
        active = self._active.get(job_id)
        if active is not None:
            active.paused = False
            if isinstance(active.run, EncodeRun):
                await active.run.resume()
            self._on_event(JobPaused(job_id, paused=False))

    def is_active(self, job_id: int) -> bool:
        return job_id in self._active

    def is_paused(self, job_id: int) -> bool:
        active = self._active.get(job_id)
        return active is not None and active.paused

    def set_queue_paused(self, name: str, *, paused: bool) -> None:
        self._store.update_queue(name, paused=paused)
        self._emit_queue(name)
        self._wake.set()

    def update_queue(
        self,
        name: str,
        *,
        concurrency: int | None = None,
        on_failure: OnFailure | None = None,
        on_done: OnDone | None = None,
    ) -> None:
        self._store.update_queue(name, concurrency=concurrency, on_failure=on_failure, on_done=on_done)
        self._emit_queue(name)
        self._wake.set()

    def update_settings(self, settings: Settings) -> None:
        """Use new settings. Running jobs keep the binaries they started with."""
        self._settings = settings
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    async def run(self, *, until_idle: bool = False, keep_alive: Callable[[], float] | None = None) -> None:
        """
        Start jobs as queues allow.
        Cancelling this coroutine cancels the running jobs.

        With ``until_idle``, return when nothing can run and ``keep_alive()`` is 0 or less.
        ``keep_alive()`` returns how many more seconds an idle scheduler stays.
        It is checked again after that time, at the latest after ``poll_interval``, or on ``wake()``.
        """
        # A new Event per run: an asyncio.Event belongs to the first loop that waits on it.
        self._wake = asyncio.Event()
        self._store.recover_interrupted()
        keep_alive = keep_alive or (lambda: 0.0)
        try:
            while True:
                self._wake.clear()
                self._start_ready_jobs()

                wait = self._poll_interval
                if until_idle and not self._active:
                    stay = keep_alive()
                    if stay <= 0:
                        return
                    wait = min(wait, stay)

                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(wait):
                        await self._wake.wait()
        finally:
            running = [active.task for active in self._active.values() if active.task is not None]
            for task in running:
                task.cancel()
            await asyncio.gather(*running, return_exceptions=True)

    # Scheduling
    def _start_ready_jobs(self) -> None:
        limit = self._settings.max_parallel_jobs
        for queue in self._store.list_queues():
            if queue.paused:
                continue
            in_queue = sum(1 for active in self._active.values() if active.job.queue == queue.name)
            for job in self._store.pending_jobs(queue.name):
                if in_queue >= queue.concurrency:
                    break
                if limit and len(self._active) >= limit:
                    return
                if job.id in self._active:
                    continue
                active = _ActiveJob(job)
                self._active[job.id] = active
                active.task = asyncio.create_task(self._run_job(active), name=f"job-{job.id}")
                in_queue += 1

    def _ensure_queue(self, name: str) -> None:
        self._store.ensure_queue(name, on_failure=self._settings.on_failure, on_done=self._settings.on_done)

    def _task_rows(self, spec: JobSpec) -> list[tuple[TaskKind, str]]:
        return [(task.kind, task.label) for task in plan_tasks(spec, self._adapters)]

    def _emit_queue(self, name: str) -> None:
        queue = self._store.get_queue(name)
        if queue is not None:
            self._on_event(QueueChanged(queue))

    async def _run_job(self, active: _ActiveJob) -> None:
        job = active.job
        self._set_job(job.id, State.RUNNING)
        try:
            state, reason = await self._execute(active)
        except asyncio.CancelledError:
            if not active.cancelled:
                self._set_job(job.id, State.CANCELLED, CLOSED_REASON)
                raise
            # cancel_job() cancelled this task during validation or probing.
            state, reason = State.CANCELLED, None
        except Exception:  # ruff: ignore[catch-exception-or-base-exception] - a bug in one job must not stop the other queues
            state, reason = State.FAILED, f"Unexpected error:\n{traceback.format_exc()}"
        finally:
            del self._active[job.id]
            self._wake.set()

        if active.cancelled:
            state, reason = State.CANCELLED, "Cancelled by the user"
        self._set_job(job.id, state, reason)

        queue = self._store.get_queue(job.queue)
        if queue is not None and not queue.paused and self._pauses_after(queue, state):
            self.set_queue_paused(job.queue, paused=True)

    def _pauses_after(self, queue: QueueRecord, state: State) -> bool:
        # Pauses after a failure with ``on_failure = stop`` and after its last job with ``on_done = paused``
        if state == State.FAILED and queue.on_failure is OnFailure.STOP:
            return True
        if queue.on_done is not OnDone.PAUSED:
            return False
        running = any(active.job.queue == queue.name for active in self._active.values())
        return not running and not self._store.pending_jobs(queue.name)

    def _set_job(self, job_id: int, state: State, reason: str | None = None) -> None:
        self._store.set_job_state(job_id, state, reason)
        self._on_event(JobChanged(job_id, state, reason))

    def _set_task(self, job_id: int, index: int, state: State, reason: str | None = None) -> None:
        self._store.set_task_state(job_id, index, state, reason)
        self._on_event(TaskChanged(job_id, index, state, reason))

    # Running a job
    async def _execute(self, active: _ActiveJob) -> tuple[State, str | None]:
        job = active.job
        spec = job.spec
        try:
            python = self._resolve_python(spec)
            await envs.validate(python, self._worker)
            self._store.remember_interpreter(spec.script.parent, python)
            outputs, _logs = await probe(python, self._worker, spec.script, spec.script_args)
        except (WorkerError, TaskFailedError) as error:
            return State.FAILED, str(error)

        planned = plan_tasks(spec, self._adapters)
        for record, task in zip(self._store.tasks(job.id), planned, strict=True):
            if active.cancelled:
                return State.CANCELLED, None
            if record.state == State.DONE and task.output.exists():
                continue

            self._set_task(job.id, record.index, State.RUNNING)
            log_path = self._paths.task_log(job.id, record.index)
            log_path.parent.mkdir(parents=True, exist_ok=True)

            # Line-buffered: the TUI re-reads this file while the task runs.
            with log_path.open("a", encoding="utf-8", buffering=1) as log:
                log.write(f"=== started {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}: {record.label}\n")
                try:
                    if task.track is None:
                        state, reason = await self._mux(active, record.index, spec, outputs, log)
                    else:
                        state, reason = await self._encode(
                            active,
                            record.index,
                            python,
                            spec,
                            task.track,
                            outputs,
                            log,
                            record.state in STOPPED,
                            record.patch,
                        )
                except (TaskFailedError, OSError) as error:  # OSError: an output folder cannot be created, for example.
                    state, reason = State.FAILED, str(error)
                except asyncio.CancelledError:
                    state = State.CANCELLED  # Stopped from outside (quit, or cancel during start-up): record why.
                    reason = "Cancelled by the user" if active.cancelled else CLOSED_REASON
                    log.write(f"=== {state}: {reason}\n")
                    self._set_task(job.id, record.index, state, reason)
                    raise
                except Exception:
                    # A bug. _run_job fails the job; the task must not stay "running".
                    reason = f"Unexpected error:\n{traceback.format_exc()}"
                    log.write(f"=== {State.FAILED}: {reason}\n")
                    self._set_task(job.id, record.index, State.FAILED, reason)
                    raise
                if reason:
                    log.write(f"=== {state}: {reason}\n")

            self._set_task(job.id, record.index, state, reason)
            if state == State.DONE and record.patch:
                # After the state: a crash in between must not make the task encode everything again.
                self._store.clear_patch(job.id, record.index)
            if state != State.DONE:
                return state, f"{record.label}: {reason}"

        if spec.mux is not None and not spec.mux.keep_intermediates:
            for track in spec.tracks:
                track.output.unlink(missing_ok=True)
            for folder in {track.output.parent for track in spec.tracks}:
                # Only an empty folder is removed, such as the raw folder of the tracks.
                with contextlib.suppress(OSError):
                    folder.rmdir()
        return State.DONE, None

    def _resolve_python(self, spec: JobSpec) -> Path:
        """Job setting, then a detected venv, then the last one used for the folder, then the default."""
        if spec.python is not None:
            return spec.python
        candidates = envs.find_candidates(spec.script)
        if candidates:
            return candidates[0].python
        remembered = self._store.interpreter_for(spec.script.parent)
        if remembered is not None:
            return remembered
        if self._settings.default_python is not None:
            return self._settings.default_python
        raise TaskFailedError(
            f"No Python found for {spec.script}: no venv next to it, none remembered, and no default_python setting"
        )

    def _binary(self, explicit: str | None, tool: str, default: str) -> str:
        binary = self._settings.resolve_binary(tool, default, explicit)
        if binary is None:
            where = explicit or self._settings.tools.get(tool) or f"{default} in PATH"
            raise TaskFailedError(f"{tool} was not found ({where}). Install it, or set [tools] {tool} in settings")
        return binary

    def _output_handler(self, job_id: int, index: int, log: TextIO) -> Callable[[RunEvent], None]:
        def handle(event: RunEvent) -> None:
            if isinstance(event, LogLine):
                log.write(f"[{event.source}] {event.text}\n")
            self._on_event(TaskOutput(job_id, index, event))

        return handle

    async def _encode(
        self,
        active: _ActiveJob,
        index: int,
        python: Path,
        spec: JobSpec,
        track_index: int,
        outputs: dict[int, NodeInfo],
        log: TextIO,
        continuing: bool = False,
        patch: tuple[FrameRange, ...] = (),
    ) -> tuple[State, str | None]:
        track: TrackSpec = spec.tracks[track_index]
        adapter = self._adapters[track.encoder.tool]

        try:
            node = find_output(outputs, track.node, video=adapter.is_video)
        except ValueError as error:
            raise TaskFailedError(str(error)) from error

        if (node["kind"] == "video") != adapter.is_video:
            raise TaskFailedError(f"{adapter.name} needs a {'video' if adapter.is_video else 'audio'} node")
        if node["kind"] == "video" and node["y4m_problem"]:
            raise TaskFailedError(f"Output {node['index']} cannot be encoded: {node['y4m_problem']}")

        frames = node["num_frames"]
        binary = self._binary(track.encoder.binary, adapter.name, adapter.default_binary)
        track.output.parent.mkdir(parents=True, exist_ok=True)
        base = EncodeSpec(
            python=python,
            worker=self._worker,
            script=spec.script,
            node=node["index"],
            adapter=adapter,
            encoder_command=(),
            expected_frames=frames,
            script_args=spec.script_args,
        )

        if patch:
            if adapter.stream is None or node["kind"] != "video":
                raise TaskFailedError(f"{adapter.name} encodes cannot be patched")
            return await self._patch(active, index, log, track, adapter.stream, binary, node, base, patch)

        plan: continuation.Plan | None = None
        if adapter.stream is not None:
            if continuing and node["kind"] == "video":
                plan = await asyncio.to_thread(continuation.prepare, track.output, adapter.stream, frames)
                if plan.start:
                    node = continuation.continued_node(node, plan.start)
                    log.write(f"=== continue: frame {plan.start} of {frames}, into {plan.target.name}\n")
                else:
                    log.write("=== continue: the partial output has no complete GOP, so the encode starts again\n")
            else:
                # Parts left by an older continue or patch must not mix with this encode.
                continuation.remove_parts(track.output)
                continuation.remove_parts(track.output, name=patching.PIECE)

        command = adapter.build_args(
            binary,
            track.output if plan is None else plan.target,
            node,
            options=track.encoder.options,
            extra_args=track.encoder.extra_args,
        )
        result = await self._run_encode(
            active,
            index,
            log,
            base._replace(encoder_command=command, start=0 if plan is None else plan.start),
        )

        if result.status is Status.DONE and plan is not None and adapter.stream is not None:
            await asyncio.to_thread(continuation.finish, track.output, plan, adapter.stream, frames)

        return State(result.status), result.reason

    async def _patch(
        self,
        active: _ActiveJob,
        index: int,
        log: TextIO,
        track: TrackSpec,
        codec: Codec,
        binary: str,
        node: VideoNodeInfo,
        base: EncodeSpec,
        ranges: tuple[FrameRange, ...],
    ) -> tuple[State, str | None]:
        pieces = await asyncio.to_thread(patching.prepare, track.output, codec, ranges, node["num_frames"])
        total = sum(piece.frames for piece in pieces)
        log.write(
            f"=== patch: frames {', '.join(map(str, ranges))} grow to the IDR frames around them: "
            f"{', '.join(str(piece.range) for piece in pieces)} ({total} of {node['num_frames']} frames)\n"
        )

        counted = 0
        for number, piece in enumerate(pieces, start=1):
            log.write(f"=== patch: piece {number}/{len(pieces)}, frames {piece.range}, into {piece.target.name}\n")
            command = base.adapter.build_args(
                binary,
                piece.target,
                patching.piece_node(node, piece),
                options=track.encoder.options,
                extra_args=track.encoder.extra_args,
            )
            result = await self._run_encode(
                active,
                index,
                log,
                base._replace(encoder_command=command, start=piece.start, end=piece.end, progress=(counted, total)),
            )
            if result.status is not Status.DONE:
                return State(result.status), result.reason
            counted += piece.frames

        await asyncio.to_thread(patching.finish, track.output, pieces, codec)
        log.write(f"=== patch: spliced into {track.output.name}\n")
        return State.DONE, None

    async def _run_encode(self, active: _ActiveJob, index: int, log: TextIO, spec: EncodeSpec) -> EncodeResult:
        """Run one encode. Cancel and pause reach it through ``active.run``."""
        log.write(f"=== encoder: {format_command(spec.encoder_command)}\n")
        run = EncodeRun(spec, self._output_handler(active.job.id, index, log))
        active.run = run
        if active.paused:
            await run.pause()
        try:
            return await run.run()
        except OSError as error:
            raise TaskFailedError(f"Cannot start the encode: {error}") from error
        finally:
            active.run = None

    async def _mux(
        self,
        active: _ActiveJob,
        index: int,
        spec: JobSpec,
        outputs: dict[int, NodeInfo],
        log: TextIO,
    ) -> tuple[State, str | None]:
        assert spec.mux is not None

        tracks: list[mkvmerge.MuxTrack] = []
        for track in spec.tracks:
            try:
                node = find_output(outputs, track.node, video=self._adapters[track.encoder.tool].is_video)
            except ValueError:
                node = None  # A track encoded by an earlier run, before the script changed.
            fps = Fraction(node["fps_num"], node["fps_den"]) if node is not None and node["kind"] == "video" else None
            tracks.append(mkvmerge.MuxTrack(path=track.output, meta=track.meta, fps=fps))
        binary = self._binary(None, "mkvmerge", mkvmerge.DEFAULT_BINARY)

        try:
            attachments = mkvmerge.find_attachments(spec.mux.attachments)
        except ValueError as error:
            raise TaskFailedError(f"Cannot mux: {error}") from error

        spec.mux.output.parent.mkdir(parents=True, exist_ok=True)
        # mkvmerge writes a temporary file, renamed only on success.
        target = spec.mux.output.with_name(f"{spec.mux.output.name}.muxing")
        command = mkvmerge.build_args(binary, spec.mux._replace(output=target), tracks, attachments)

        log.write(f"=== muxer: {format_command(command)}\n")
        run = MuxRun(command, self._output_handler(active.job.id, index, log))
        active.run = run
        try:
            try:
                result = await run.run()
            except OSError as error:
                raise TaskFailedError(f"Cannot start mkvmerge: {error}") from error
            finally:
                active.run = None
            if result.status == Status.DONE:
                # An OSError here fails the task.
                target.replace(spec.mux.output)
        finally:
            target.unlink(missing_ok=True)
        return State(result.status), result.reason

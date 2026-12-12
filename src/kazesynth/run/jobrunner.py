"""Runs one job: probes the script, then encodes its tracks and muxes them, one task at a time."""

import asyncio
import contextlib
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import TextIO

from kazesynth_worker.protocol import NodeInfo, VideoNodeInfo

from ..adapters import Adapter, mkvmerge
from ..config.settings import Settings
from ..core.annexb import Codec
from ..core.events import LogLine, RunEvent, SchedulerEvent, TaskChanged, TaskOutput
from ..core.exception import TaskFailedError
from ..core.model import FrameRange, JobRecord, JobSpec, State, TrackSpec
from ..core.paths import Paths
from ..store import Store
from . import continuation, envs, patching
from .planning import CLOSED_REASON, STOPPED, plan_tasks
from .runner import EncodeResult, EncodeRun, EncodeSpec, MuxRun, Status
from .workerio import WorkerError, find_output, format_command, probe


@dataclass(slots=True)
class ActiveJob:
    """A job the scheduler is running."""

    job: JobRecord
    run: EncodeRun | MuxRun | None = None
    cancelled: bool = False
    paused: bool = False
    task: asyncio.Task[None] | None = field(default=None, repr=False)


class JobRunner:
    """Executes one job to completion. The scheduler owns when jobs start; this owns how one runs."""

    def __init__(
        self,
        store: Store,
        settings: Settings,
        paths: Paths,
        worker: Path,
        *,
        adapters: Mapping[str, Adapter],
        on_event: Callable[[SchedulerEvent], None],
    ) -> None:
        self._store = store
        self._settings = settings
        self._paths = paths
        self._worker = worker
        self._adapters = adapters
        self._on_event = on_event

    def update_settings(self, settings: Settings) -> None:
        """Use new settings. Running jobs keep the binaries they started with."""
        self._settings = settings

    async def run(self, active: ActiveJob) -> tuple[State, str | None]:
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
                    # A bug. The scheduler fails the job; the task must not stay "running".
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

    def _set_task(self, job_id: int, index: int, state: State, reason: str | None = None) -> None:
        self._store.set_task_state(job_id, index, state, reason)
        self._on_event(TaskChanged(job_id, index, state, reason))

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
        active: ActiveJob,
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
        active: ActiveJob,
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

    async def _run_encode(self, active: ActiveJob, index: int, log: TextIO, spec: EncodeSpec) -> EncodeResult:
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
        active: ActiveJob,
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

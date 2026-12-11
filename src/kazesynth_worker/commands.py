"""The worker commands. This module imports VapourSynth, so ``__main__`` imports it lazily."""

from __future__ import annotations

import argparse
import errno
import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import BinaryIO

import vapoursynth as vs

from . import script, streams, wave, y4m, zones
from .exception import ZonesError
from .protocol import (
    DoneEvent,
    EnvEvent,
    ErrorEvent,
    EventType,
    ExitCode,
    OutputFormat,
    OutputsEvent,
    ProgressEvent,
    StartEvent,
)

PROGRESS_INTERVAL = 0.25


def main(ns: argparse.Namespace, frames_out: BinaryIO) -> ExitCode:
    match ns.command:
        case "env":
            return env()
        case "probe":
            return probe(ns.script, ns.args)
        case _:
            return render(
                frames_out,
                ns.script,
                ns.args,
                node_index=ns.node,
                fmt=ns.format,
                supervised=ns.supervised,
                start=ns.start,
                end=ns.end,
            )


def env() -> ExitCode:
    streams.emit(
        EnvEvent(
            type=EventType.ENV,
            python_version=".".join(map(str, sys.version_info[:3])),
            python_executable=sys.executable,
            vapoursynth_version=str(vs.core.core_version),
            vapoursynth_api=str(vs.core.api_version),
        )
    )
    return ExitCode.OK


def probe(path: Path, args: list[tuple[str, str]]) -> ExitCode:
    loaded = _load_script(path, args)
    if loaded is None:
        return ExitCode.SCRIPT_ERROR

    outputs, namespace = loaded
    frames = {
        index: output.clip.num_frames for index, output in outputs.items() if not isinstance(output, vs.AudioNode)
    }

    try:
        found = zones.parse(namespace.get(zones.GLOBAL_NAME), frames)
    except ZonesError as error:
        streams.emit(ErrorEvent(type=EventType.ERROR, kind="script", message=str(error)))
        return ExitCode.SCRIPT_ERROR

    streams.emit(
        OutputsEvent(
            type=EventType.OUTPUTS,
            outputs=[script.describe(index, output, found.get(index, [])) for index, output in sorted(outputs.items())],
        )
    )
    return ExitCode.OK


def render(
    frames_out: BinaryIO,
    path: Path,
    args: list[tuple[str, str]],
    *,
    node_index: int,
    fmt: OutputFormat,
    supervised: bool,
    start: int = 0,
    end: int | None = None,
) -> ExitCode:
    # Start reading commands before the script loads. A pause sent while a slow script
    # loads must already be in effect when the first frame is written.
    running = threading.Event()
    running.set()
    streams.start_command_reader(running, exit_on_eof=supervised)

    loaded = _load_script(path, args)
    if loaded is None:
        return ExitCode.SCRIPT_ERROR

    outputs, _namespace = loaded
    if node_index not in outputs:
        streams.emit(ErrorEvent(type=EventType.ERROR, kind="node", message=f"Output {node_index} does not exist"))
        return ExitCode.SCRIPT_ERROR

    selected = _select_node(outputs[node_index], fmt)
    if isinstance(selected, str):
        streams.emit(
            ErrorEvent(
                type=EventType.ERROR,
                kind="node",
                message=f"Output {node_index} cannot be written as {fmt}: {selected}",
            )
        )
        return ExitCode.SCRIPT_ERROR

    if start or end is not None:
        if (problem := _range_problem(selected, start, end)) is not None:
            streams.emit(ErrorEvent(type=EventType.ERROR, kind="node", message=f"Output {node_index}: {problem}"))
            return ExitCode.SCRIPT_ERROR
        # A stopped encode continues at start. A patch also stops before end.
        selected = selected[start:end]

    streams.emit(StartEvent(type=EventType.START, node=node_index, format=fmt, total_frames=selected.num_frames))

    return _write(frames_out, selected, fmt, running)


def _load_script(path: Path, args: list[tuple[str, str]]) -> tuple[dict[int, script.Output], dict[str, object]] | None:
    try:
        return script.load(path, dict(args))
    except Exception:  # ruff: ignore[catch-exception-or-base-exception]
        streams.emit(ErrorEvent(type=EventType.ERROR, kind="script", message=traceback.format_exc()))
        return None


def _select_node(output: script.Output, fmt: OutputFormat) -> vs.VideoNode | vs.AudioNode | str:
    if fmt is OutputFormat.Y4M:
        if isinstance(output, vs.AudioNode):
            return "it is audio, not video"

        problem = y4m.check_clip(output.clip)
        return output.clip if problem is None else problem

    if not isinstance(output, vs.AudioNode):
        return "it is video, not audio"

    return output


def _range_problem(node: vs.VideoNode | vs.AudioNode, start: int, end: int | None) -> str | None:
    if isinstance(node, vs.AudioNode):
        return "--start and --end only work with video"
    if not 0 <= start < node.num_frames:
        return f"--start {start} is not a frame of the clip (0 to {node.num_frames - 1})"
    if end is not None and not start < end <= node.num_frames:
        return f"--end {end} must be after --start {start} and at most {node.num_frames}, the number of frames"
    return None


def _write(
    frames_out: BinaryIO,
    node: vs.VideoNode | vs.AudioNode,
    fmt: OutputFormat,
    running: threading.Event,
) -> ExitCode:
    total = node.num_frames
    written = 0
    started = last_report = time.perf_counter()

    def on_progress(frame: int, _total: int) -> None:
        # ``output`` calls this in this thread, after each frame is written.
        nonlocal written, last_report

        written = frame
        if not running.is_set():
            # Push what is buffered, so the encoder is not waiting on half a frame.
            frames_out.flush()
            running.wait()

        now = time.perf_counter()

        if now - last_report >= PROGRESS_INTERVAL:
            last_report = now
            streams.emit(ProgressEvent(type=EventType.PROGRESS, frame=frame, total=total))

    try:
        if isinstance(node, vs.VideoNode):
            node.output(frames_out, y4m=True, progress_update=on_progress)
        elif fmt is OutputFormat.W64:
            node.output(frames_out, w64=True, progress_update=on_progress)
        else:
            frames_out.write(wave.wav_header(node))
            node.output(frames_out, progress_update=on_progress)
        frames_out.flush()
    except OSError as error:
        # On Windows, writing to a pipe whose reader is gone can raise EINVAL.
        if not (isinstance(error, BrokenPipeError) or error.errno in {errno.EPIPE, errno.EINVAL}):
            raise

        streams.emit(
            ErrorEvent(type=EventType.ERROR, kind="broken_pipe", message="The encoder closed its input", frames=written)
        )
        # Skip normal shutdown: flushing the dead pipe again would only raise.
        os._exit(ExitCode.BROKEN_PIPE)

    elapsed = time.perf_counter() - started
    streams.emit(ProgressEvent(type=EventType.PROGRESS, frame=written, total=total))
    streams.emit(DoneEvent(type=EventType.DONE, frames=written, seconds=elapsed))

    return ExitCode.OK

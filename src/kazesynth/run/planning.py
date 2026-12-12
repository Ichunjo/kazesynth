"""Turning a job spec into the tasks that run it."""

from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from ..adapters import Adapter
from ..core.model import JobSpec, State, TaskKind

CLOSED_REASON = "Stopped because Kazé was closed"
"""The reason saved for a job and its task when the scheduler is stopped."""
STOPPED = frozenset({State.CANCELLED, State.FAILED})
"""In a pending job, a video task in one of these states continues from its partial output."""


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

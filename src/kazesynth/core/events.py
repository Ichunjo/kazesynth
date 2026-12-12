"""
The events of the scheduler and the runner, and the progress events of a running task.
The control protocol serializes them, and the TUI and CLI render them,
so they live here and neither side imports the other for them.
"""

from typing import Literal, NamedTuple

from .model import QueueRecord, State
from .types import EncoderProgress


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


type RunEvent = Progress | MuxProgress | LogLine
"""Progress or a log line from a running task."""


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


type SchedulerEvent = JobChanged | TaskChanged | TaskOutput | QueueChanged | JobPaused

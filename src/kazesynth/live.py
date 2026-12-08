"""The live progress of running jobs, built from scheduler events."""

from dataclasses import dataclass

from .control import ControlEvent
from .model import State
from .runner import MuxProgress, Progress
from .scheduler import JobChanged, TaskChanged, TaskOutput


@dataclass(slots=True)
class TaskProgress:
    index: int
    frame: int = 0
    total: int = 0
    fps: float = 0.0
    eta: str | None = None
    bitrate_kbps: float | None = None
    mux_percent: int | None = None

    @property
    def percent(self) -> float:
        return (
            float(self.mux_percent)
            if self.mux_percent is not None
            else 100.0 * self.frame / self.total
            if self.total
            else 0.0
        )

    def text(self, *, paused: bool = False) -> str:
        """While paused, the speed and the ETA are stale, so they are left out."""
        if self.mux_percent is not None:
            return f"mux {self.mux_percent}%"
        parts = [f"{self.percent:5.1f}%", f"{self.frame}/{self.total}"]
        if not paused:
            parts.append(f"{self.fps:.2f} fps")
        if self.bitrate_kbps is not None:
            parts.append(f"{self.bitrate_kbps:.0f} kb/s")
        if self.eta and not paused:
            parts.append(f"eta {self.eta}")
        return " · ".join(parts)


class LiveState:
    """The current task progress of each running job."""

    def __init__(self) -> None:
        self._progress: dict[int, TaskProgress] = {}

    def get(self, job_id: int) -> TaskProgress | None:
        return self._progress.get(job_id)

    def clear(self) -> None:
        self._progress.clear()

    def apply(self, event: ControlEvent) -> None:
        match event:
            case JobChanged(job_id=job_id, state=state) if state != State.RUNNING:
                self._progress.pop(job_id, None)
            case TaskChanged(job_id=job_id, index=index, state=State.RUNNING):
                self._progress[job_id] = TaskProgress(index)
            case TaskOutput(job_id=job_id, index=index, event=Progress() as progress):
                current = self._task(job_id, index)
                current.frame, current.total, current.fps = progress.frame, progress.total, progress.fps
                current.eta = progress.eta
                if progress.encoder is not None:
                    current.bitrate_kbps = progress.encoder.bitrate_kbps
            case TaskOutput(job_id=job_id, index=index, event=MuxProgress(percent=percent)):
                self._task(job_id, index).mux_percent = percent
            case _:
                pass

    def _task(self, job_id: int, index: int) -> TaskProgress:
        current = self._progress.get(job_id)
        if current is None or current.index != index:
            current = self._progress[job_id] = TaskProgress(index)
        return current

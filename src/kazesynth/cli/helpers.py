import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Self

from .. import envs
from ..adapters import ADAPTERS
from ..config import Settings, load_presets
from ..jobfile import load_job_file
from ..model import EncoderSettings, JobSpec
from ..paths import Paths, default_paths
from ..runner import LogLine, MuxProgress, Progress, RunEvent
from ..scheduler import JobChanged, JobPaused, QueueChanged, SchedulerEvent, TaskChanged, TaskOutput
from ..store import Store
from ..tools import missing_tools
from ..workerio import WorkerError
from ..workerpkg import worker_path


class Context(NamedTuple):
    paths: Paths
    settings: Settings
    presets: dict[str, EncoderSettings]
    worker: Path

    @classmethod
    def get(cls) -> Self:
        paths = default_paths()
        return cls(
            paths=paths,
            settings=Settings.load(paths.settings_file),
            presets=load_presets(paths.presets_dir),
            worker=worker_path(paths.cache),
        )

    def store(self) -> Store:
        return Store(self.paths.database, ADAPTERS)


def script_args(items: list[str] | None) -> dict[str, str]:
    """Parse `--arg key=value` items."""
    result: dict[str, str] = {}
    for item in items or ():
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"--arg expects key=value, got {item!r}")
        result[key] = value
    return result


def load_specs(context: Context, files: Sequence[Path]) -> list[JobSpec]:
    """Load job files and warn about tools that cannot be found."""
    specs = [load_job_file(path, context.presets, ADAPTERS) for path in files]
    for path, spec in zip(files, specs, strict=True):
        missing = missing_tools(spec, context.settings, ADAPTERS)
        if missing:
            print(f"warning: {path}: not found: {', '.join(missing)}. The job will fail.", file=sys.stderr)
    return specs


def resolve_python(script: Path, python: Path | None) -> Path:
    if python is not None:
        return python
    candidates = envs.find_candidates(script)
    if not candidates:
        raise WorkerError(f"No virtual environment found for {script}. Pass --python.")
    print(f"Using {candidates[0].python} ({candidates[0].source})", file=sys.stderr)
    return candidates[0].python


class Printer:
    """Prints runner and scheduler events. Progress redraws one line on a terminal."""

    def __init__(self, *, timestamps: bool = False) -> None:
        self._tty = sys.stderr.isatty()
        self._timestamps = timestamps
        self._progress_shown = False

    def line(self, text: str) -> None:
        if self._progress_shown:
            sys.stderr.write("\r\033[K")
            self._progress_shown = False
        if self._timestamps:
            text = f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} {text}"
        print(text, file=sys.stderr)

    def progress(self, text: str) -> None:
        if self._tty:
            sys.stderr.write(f"\r\033[K{text}")
            sys.stderr.flush()
            self._progress_shown = True

    def finish(self) -> None:
        if self._progress_shown:
            sys.stderr.write("\n")
            self._progress_shown = False

    def run_event(self, prefix: str, event: RunEvent) -> None:
        match event:
            case LogLine(source=source, text=text):
                self.line(f"{prefix}[{source}] {text}")
            case MuxProgress(percent=percent):
                self.progress(f"{prefix}mux {percent}%")
            case Progress():
                percent = 100.0 * event.frame / event.total if event.total else 0.0
                text = f"{prefix}[{percent:5.1f}%] {event.frame}/{event.total} frames, {event.fps:.2f} fps"
                if event.encoder is not None and event.encoder.bitrate_kbps is not None:
                    text += f", {event.encoder.bitrate_kbps:.2f} kb/s"
                if event.encoder is not None and event.encoder.eta:
                    text += f", eta {event.encoder.eta}"
                self.progress(text)

    def scheduler_event(self, event: SchedulerEvent) -> None:
        match event:
            case JobChanged(job_id=job_id, state=state, reason=reason):
                self.line(f"job {job_id}: {state}" + (f"\n  {reason}" if reason else ""))
            case TaskChanged(job_id=job_id, index=index, state=state):
                self.line(f"job {job_id} task {index}: {state}")
            case TaskOutput(job_id=job_id, index=index, event=run_event):
                self.run_event(f"job {job_id} task {index} ", run_event)
            case QueueChanged(queue=queue):
                self.line(f"queue {queue.name}: {'paused' if queue.paused else 'running'}")
            case JobPaused(job_id=job_id, paused=paused):
                self.line(f"job {job_id}: {'paused' if paused else 'resumed'}")

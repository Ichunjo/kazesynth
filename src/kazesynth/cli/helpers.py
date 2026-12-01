import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Self

from .. import envs
from ..adapters import ADAPTERS
from ..config import ProjectConfig, Settings, load_presets
from ..exception import ConfigError
from ..jobfile import load_job_file
from ..jobtemplate import expand, parse_assignments, template_queue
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


class LoadedJob(NamedTuple):
    source: str
    """The job file, or the job template, that the job comes from."""
    spec: JobSpec
    queue: str


def load_jobs(context: Context, items: Sequence[str], queue: str | None) -> list[LoadedJob]:
    """
    Load job files and job templates, in order, and warn about tools that cannot be found.

    - An item that is a file is a job file.
    - Any other item is the name of a job template of the project of the current folder.
    - The ``key=values`` items after a template name are its values.
    - The queue is ``queue``, then the queue of the template, then the default queue.
    """
    entries: list[tuple[str, list[str] | None]] = []  # an item, and the key=values of a template
    for item in items:
        if Path(item).is_file():
            entries.append((item, None))
            continue
        if "=" not in item:
            entries.append((item, []))
            continue
        assignments = entries[-1][1] if entries else None
        if assignments is None:
            raise ConfigError(f"{item!r} is not a file, and it does not come after a job template name")
        assignments.append(item)

    project: ProjectConfig | None = None
    jobs: list[LoadedJob] = []
    for item, assignments in entries:
        if assignments is None:
            spec = load_job_file(Path(item), context.presets, ADAPTERS)
            jobs.append(LoadedJob(item, spec, queue or "default"))
            continue

        project = project or ProjectConfig.find(Path.cwd(), context.presets)
        if project is None or item not in project.jobs:
            where = f"{project.path} has no job template with that name" if project else "there is no project file here"
            known = f" (known: {', '.join(sorted(project.jobs))})" if project and project.jobs else ""
            raise ConfigError(f"{item!r} is not a job file, and {where}{known}")

        specs = expand(project, item, parse_assignments(assignments), context.presets, ADAPTERS)
        job_queue = queue or template_queue(project.jobs[item]) or "default"
        jobs.extend(LoadedJob(f"template {item}", spec, job_queue) for spec in specs)

    for job in jobs:
        missing = missing_tools(job.spec, context.settings, ADAPTERS)
        if missing:
            print(f"warning: {job.source}: not found: {', '.join(missing)}. The job will fail.", file=sys.stderr)
    return jobs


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

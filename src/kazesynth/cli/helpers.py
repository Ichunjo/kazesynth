from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Self

from rich.console import Console, Group
from rich.live import Live
from rich.text import Text

from .. import envs
from ..adapters import ADAPTERS
from ..config import ProjectConfig, Settings, load_presets
from ..exception import ConfigError
from ..jobfile import load_job_file
from ..jobtemplate import expand, parse_assignments, template_queue
from ..model import EncoderSettings, JobSpec, State
from ..paths import Paths, default_paths
from ..runner import LogLine, MuxProgress, Progress, RunEvent
from ..scheduler import JobChanged, JobPaused, QueueChanged, SchedulerEvent, TaskChanged, TaskOutput
from ..store import Store
from ..tools import missing_tools
from ..workerio import WorkerError
from ..workerpkg import worker_path
from .console import err, styled_state, warning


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
            warning(f"{job.source}: not found: {', '.join(missing)}. The job will fail.")
    return jobs


def resolve_python(script: Path, python: Path | None) -> Path:
    if python is not None:
        return python
    candidates = envs.find_candidates(script)
    if not candidates:
        raise WorkerError(f"No virtual environment found for {script}. Pass --python.")
    err.print(f"Using {candidates[0].python} ({candidates[0].source})")
    return candidates[0].python


class Printer:
    """Prints runner and scheduler events to stderr."""

    def __init__(self, *, timestamps: bool = False, console: Console = err) -> None:
        self._console = console
        self._timestamps = timestamps
        self._progress: dict[str, Text] = {}  # the last progress line of each running task, by label
        self._live: Live | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._progress.clear()
        self._stop_live()

    def line(self, text: str | Text) -> None:
        if self._timestamps:
            text = Text.assemble(f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S} ", text)
        self._console.print(text)

    def progress(self, label: str, text: Text) -> None:
        """Show ``text`` as the progress line of ``label``. Only on a terminal."""
        if not self._console.is_interactive:
            return
        text.no_wrap = True
        text.overflow = "ellipsis"
        new = label not in self._progress
        self._progress[label] = text
        if self._live is None:
            # stderr is redirected so that other prints go above the progress lines; stdout keeps its data
            self._live = Live(console=self._console, transient=True, redirect_stdout=False)
            self._live.start()
        # Live redraws 4 times a second. A new task shows at once.
        self._live.update(Group(*self._progress.values()), refresh=new)

    def run_event(self, label: str, event: RunEvent) -> None:
        prefix = f"{label} " if label else ""
        match event:
            case LogLine(source=source, text=text):
                self.line(Text(f"{prefix}[{source}] {text}", "dim"))
            case MuxProgress(percent=percent):
                self.progress(label, Text.assemble((prefix, "bold"), f"mux {percent}%"))
            case Progress():
                percent = 100.0 * event.frame / event.total if event.total else 0.0
                text = Text.assemble(
                    (prefix, "bold"),
                    (f"[{percent:5.1f}%]", "cyan"),
                    f" {event.frame}/{event.total} frames, {event.fps:.2f} fps",
                )
                if event.encoder is not None and event.encoder.bitrate_kbps is not None:
                    text.append(f", {event.encoder.bitrate_kbps:.2f} kb/s")
                if event.eta:
                    text.append(f", eta {event.eta}")
                self.progress(label, text)

    def scheduler_event(self, event: SchedulerEvent) -> None:
        match event:
            case JobChanged(job_id=job_id, state=state, reason=reason):
                text = Text.assemble(f"job {job_id}: ", styled_state(state))
                if reason:
                    text.append(f"\n  {reason}", "red" if state == State.FAILED else "")
                self.line(text)
            case TaskChanged(job_id=job_id, index=index, state=state):
                label = f"job {job_id} task {index}"
                if state != State.RUNNING:
                    self._drop_progress(label)
                self.line(Text.assemble(f"{label}: ", styled_state(state)))
            case TaskOutput(job_id=job_id, index=index, event=run_event):
                self.run_event(f"job {job_id} task {index}", run_event)
            case QueueChanged(queue=queue):
                self.line(Text.assemble(f"queue {queue.name}: ", styled_state("paused" if queue.paused else "running")))
            case JobPaused(job_id=job_id, paused=paused):
                self.line(Text.assemble(f"job {job_id}: ", styled_state("paused" if paused else "resumed")))

    def _drop_progress(self, label: str) -> None:
        if self._progress.pop(label, None) is None or self._live is None:
            return
        if self._progress:
            self._live.update(Group(*self._progress.values()), refresh=True)
        else:
            self._stop_live()

    def _stop_live(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import NamedTuple, Self, override

from rich.console import Console, Group
from rich.live import Live
from rich.text import Text

from ..adapters import ADAPTERS
from ..config.jobfile import load_job_file
from ..config.jobtemplate import expand, parse_assignments, template_queue
from ..config.presets import load_presets
from ..config.project import ProjectConfig
from ..config.settings import Settings
from ..config.tools import missing_tools
from ..core.events import (
    JobChanged,
    JobPaused,
    LogLine,
    MuxProgress,
    Progress,
    QueueChanged,
    RunEvent,
    SchedulerEvent,
    TaskChanged,
    TaskOutput,
)
from ..core.exception import ConfigError
from ..core.model import EncoderSettings, FrameRange, JobSpec, OnDone, OnFailure, State
from ..core.paths import Paths, default_paths
from ..ipc.client import RemoteScheduler
from ..ipc.control import ControlEvent
from ..ipc.live import LOADING_SCRIPT, STARTING
from ..run import envs
from ..run.scheduler import Scheduler
from ..run.workerio import WorkerError
from ..run.workerpkg import worker_path
from ..store import Store
from .console import err, error, styled_reason, styled_state, warning


class Context(NamedTuple):
    paths: Paths
    settings: Settings
    presets: dict[str, EncoderSettings]
    worker: Path

    def store(self) -> Store:
        return Store(self.paths.database, ADAPTERS)

    @asynccontextmanager
    async def job_control(self) -> AsyncGenerator[RemoteScheduler | LocalScheduler]:
        async with RemoteScheduler(self.paths) as client:
            if await client.connect(start=False) is not None:
                yield client
                return
        with self.store() as db:
            yield LocalScheduler(Scheduler(db, self.settings, self.paths, self.worker))

    @classmethod
    def get(cls) -> Self:
        paths = default_paths()
        return cls(
            paths=paths,
            settings=Settings.load(paths.settings_file),
            presets=load_presets(paths.presets_dir),
            worker=worker_path(paths.cache),
        )


class LocalScheduler:
    def __init__(self, scheduler: Scheduler) -> None:
        self._scheduler = scheduler

    async def add_job(self, spec: JobSpec, queue: str = "default") -> int:
        return self._scheduler.add_job(spec, queue)

    async def remove_job(self, job_id: int) -> None:
        self._scheduler.remove_job(job_id)

    async def retry_job(self, job_id: int) -> None:
        self._scheduler.retry_job(job_id)

    async def continue_job(self, job_id: int) -> None:
        self._scheduler.continue_job(job_id)

    async def patch_job(self, job_id: int, ranges: Sequence[FrameRange]) -> None:
        self._scheduler.patch_job(job_id, ranges)

    async def set_queue_paused(self, name: str, *, paused: bool) -> None:
        self._scheduler.set_queue_paused(name, paused=paused)

    async def update_queue(
        self,
        name: str,
        *,
        concurrency: int | None = None,
        on_failure: OnFailure | None = None,
        on_done: OnDone | None = None,
    ) -> None:
        self._scheduler.update_queue(name, concurrency=concurrency, on_failure=on_failure, on_done=on_done)


def script_args(items: list[str] | None) -> dict[str, str]:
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


def load_job_files(context: Context, files: Sequence[str], queue: str | None) -> list[LoadedJob]:
    """Load job files, and warn about tools that cannot be found. The queue is ``queue``, then the default queue."""
    jobs: list[LoadedJob] = []
    for item in files:
        path = Path(item)
        if not path.is_file():
            raise ConfigError(f"{item!r} is not a file. Job templates go through `kaze batch`")
        jobs.append(LoadedJob(item, load_job_file(path, context.presets, ADAPTERS), queue or "default"))

    _warn_missing_tools(context, jobs)
    return jobs


def load_template_jobs(context: Context, name: str, values: Sequence[str], queue: str | None) -> list[LoadedJob]:
    """
    Make the jobs of a job template of the project of the current folder, and warn about tools that cannot be found.

    ``values`` are ``key=values`` items. Without them, the values are found from files.
    The queue is ``queue``, then the queue of the template, then the default queue.
    """
    project = ProjectConfig.find(Path.cwd(), context.presets)
    if project is None:
        raise ConfigError("there is no kaze.toml or pyproject.toml with [tool.kaze] in this folder or its parents")

    specs = expand(project, name, parse_assignments(values), context.presets, ADAPTERS)
    job_queue = queue or template_queue(project.jobs[name]) or "default"
    jobs = [LoadedJob(f"template {name}", spec, job_queue) for spec in specs]
    _warn_missing_tools(context, jobs)
    return jobs


async def queue_jobs(context: Context, jobs: Sequence[LoadedJob]) -> None:
    async with context.job_control() as control:
        for job in jobs:
            job_id = await control.add_job(job.spec, job.queue)
            print(f"job {job_id}: {job.spec.name} ({job.source}) added to queue {job.queue}")


async def for_each_job(job_ids: Iterable[int], action: Callable[[int], Awaitable[str]]) -> int:
    """
    Run ``action`` on each job, and print the line it returns.

    A ValueError is printed, and the other jobs still run.
    Returns 1 if any job failed, else 0.
    """
    code = 0
    for job_id in job_ids:
        try:
            line = await action(job_id)
        except ValueError as exc:
            error(str(exc))
            code = 1
        else:
            print(f"job {job_id}: {line}")
    return code


def _warn_missing_tools(context: Context, jobs: Sequence[LoadedJob]) -> None:
    for job in jobs:
        if missing := missing_tools(job.spec, context.settings, ADAPTERS):
            warning(f"{job.source}: not found: {', '.join(missing)}. The job will fail.")


def resolve_python(script: Path, python: Path | None) -> Path:
    if python is not None:
        return python
    candidates = envs.find_candidates(script)
    if not candidates:
        raise WorkerError(f"No virtual environment found for {script}. Pass --python.")
    err.print(f"Using {candidates[0].python} ({candidates[0].source})")
    return candidates[0].python


class _PrinterHandler(logging.Handler):
    """Sends log records to a Printer: they get its timestamps, and print above its progress lines."""

    def __init__(self, printer: Printer) -> None:
        super().__init__()
        self._printer = printer

    @override
    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = Text(self.format(record))
            if record.levelno >= logging.ERROR:
                text = Text.assemble(("error:", "bold red"), " ", text)
            elif record.levelno >= logging.WARNING:
                text = Text.assemble(("warning:", "yellow"), " ", text)
            self._printer.line(text)
        except Exception:  # ruff: ignore[catch-exception-or-base-exception] - the logging way: report the failure, do not raise
            self.handleError(record)


class Printer:
    """
    Prints runner and scheduler events to stderr.
    Inside ``with``, it also prints the log records of the process, from level INFO.
    """

    def __init__(self, *, timestamps: bool = False, console: Console = err) -> None:
        self._console = console
        self._timestamps = timestamps
        self._progress: dict[str, Text] = {}  # the last progress line of each running task, by label
        self._live: Live | None = None
        self._handler = _PrinterHandler(self)
        self._root_level = logging.WARNING  # the level of the root logger before __enter__

    def __enter__(self) -> Self:
        root = logging.getLogger()
        self._root_level = root.level
        root.addHandler(self._handler)
        root.setLevel(logging.INFO)
        return self

    def __exit__(self, *_: object) -> None:
        root = logging.getLogger()
        root.removeHandler(self._handler)
        root.setLevel(self._root_level)
        self.stop_progress()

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

    def drop_progress(self, label: str) -> None:
        if self._progress.pop(label, None) is None or self._live is None:
            return
        if self._progress:
            self._live.update(Group(*self._progress.values()), refresh=True)
        else:
            self._stop_live()

    def stop_progress(self) -> None:
        self._progress.clear()
        self._stop_live()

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

    def starting(self, label: str, text: str = STARTING) -> None:
        """Show that ``label`` runs but has no progress yet."""
        self.progress(label, Text.assemble((f"{label} " if label else "", "bold"), (text, "dim")))

    def progress_event(self, event: ControlEvent) -> None:
        """Show only the progress of ``event``, for output that gets its lines elsewhere, like `kaze log`."""
        match event:
            case JobChanged(job_id=job_id, state=State.RUNNING):
                self.starting(f"job {job_id}", LOADING_SCRIPT)
            case JobChanged(job_id=job_id):
                self.drop_progress(f"job {job_id}")
            case TaskChanged(job_id=job_id, index=index, state=State.RUNNING):
                self.drop_progress(f"job {job_id}")
                self.starting(f"job {job_id} task {index}")
            case TaskChanged(job_id=job_id, index=index):
                self.drop_progress(f"job {job_id} task {index}")
            case TaskOutput(job_id=job_id, index=index, event=MuxProgress() | Progress() as run_event):
                self.run_event(f"job {job_id} task {index}", run_event)
            case _:
                pass

    def scheduler_event(self, event: SchedulerEvent) -> None:
        match event:
            case JobChanged(job_id=job_id, state=state, reason=reason):
                self.progress_event(event)
                text = Text.assemble(f"job {job_id}: ", styled_state(state))
                if reason:
                    text.append_text(styled_reason(state, f"\n  {reason}"))
                self.line(text)
            case TaskChanged(job_id=job_id, index=index, state=state):
                self.progress_event(event)
                self.line(Text.assemble(f"job {job_id} task {index}: ", styled_state(state)))
            case TaskOutput(job_id=job_id, index=index, event=run_event):
                self.run_event(f"job {job_id} task {index}", run_event)
            case QueueChanged(queue=queue):
                self.line(Text.assemble(f"queue {queue.name}: ", styled_state("paused" if queue.paused else "running")))
            case JobPaused(job_id=job_id, paused=paused):
                self.line(Text.assemble(f"job {job_id}: ", styled_state("paused" if paused else "resumed")))

    def _stop_live(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

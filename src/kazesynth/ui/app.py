import re
from collections.abc import Awaitable, Mapping
from pathlib import Path
from typing import ClassVar, Final, override

from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.screen import Screen
from textual.suggester import SuggestFromList
from textual.widgets import HelpPanel

from ..adapters import ADAPTERS, Adapter
from ..config import ProjectConfig, Settings, load_job_file, load_presets, write_job_file
from ..core import ConfigError, DaemonError, EncoderSettings, JobSpec, Paths, Shutdown, default_paths
from ..ipc import ControlEvent, DaemonStarter, LiveState, RemoteScheduler, ShutdownChanged, power, start_daemon
from ..run import worker_path
from ..store import Store
from .base import SchedulerUpdate
from .commands import SlashCommands
from .dialogs import ChoiceDialog, ConfirmDialog, PromptDialog
from .screens.batch import BatchScreen
from .screens.jobs import JobsScreen
from .screens.menu import MainMenu
from .screens.new_job import NewJobScreen
from .screens.presets import PresetsScreen
from .screens.queues import QueuesScreen
from .screens.settings import SettingsScreen
from .utils import PathSuggester

SHUTDOWN_SUBTITLE: Final = "shuts down when done"
"""The header subtitle while the computer shuts down once the jobs are done."""


class KazeApp(App[None]):
    TITLE = "Kazé"

    CSS_PATH = "app.tcss"

    COMMANDS = App.COMMANDS | {SlashCommands}

    BINDINGS: ClassVar = [
        Binding("slash", "command_palette", "Commands", show=False, priority=False),
        Binding("question_mark", "toggle_keys", "Keys", priority=False),
    ]

    DEFAULT_THEME: ClassVar[str] = "catppuccin-frappe"
    """Used when settings.toml has no (valid) ``theme``. A Textual built-in theme name."""

    def __init__(
        self,
        paths: Paths,
        settings: Settings,
        presets: dict[str, EncoderSettings],
        store: Store,
        worker: Path,
        adapters: Mapping[str, Adapter] = ADAPTERS,
        *,
        start: DaemonStarter = start_daemon,
        project_dir: Path | None = None,
    ) -> None:
        super().__init__()
        theme = settings.theme or self.DEFAULT_THEME
        self.theme = theme if theme in self.available_themes else self.DEFAULT_THEME
        self.paths = paths
        self.settings = settings
        self.global_presets = presets
        self.project_dir = project_dir
        self.project = ProjectConfig.find(project_dir, presets) if project_dir is not None else None
        self.store = store
        self.worker = worker
        self.adapters = adapters
        self.live = LiveState()
        self.scheduler = RemoteScheduler(paths, on_event=self._on_scheduler_event, start_daemon=start)

        self._quitting = False
        self._shutdown_started = False

    @property
    def presets(self) -> dict[str, EncoderSettings]:
        """The presets of new jobs. A project preset wins over a global preset with the same name."""
        project = self.global_presets.copy()
        if self.project is not None:
            project |= self.project.presets
        return project

    @property
    def error_color(self) -> str:
        return self.theme_color("$error")

    @property
    def success_color(self) -> str:
        return self.theme_color("$success")

    def on_mount(self) -> None:
        if self.settings.theme is not None and self.settings.theme not in self.available_themes:
            self.notify(f"Unknown theme {self.settings.theme!r} in settings; using {self.theme}.", severity="warning")
        self.push_screen(MainMenu())
        # After the menu is mounted: a failed start exits the app, which must not cut the mount short.
        self.call_after_refresh(lambda: self.run_worker(self._stay_connected(), name="control", exit_on_error=True))

    # Shared state
    def reload_presets(self) -> None:
        """
        Read the global presets and the project config again. Keep the old values of a broken file.

        The global presets come first: project presets can build on them.
        """
        try:
            self.global_presets = load_presets(self.paths.presets_dir)
        except ConfigError as error:
            self.notify(str(error), severity="error", timeout=10)

        if self.project_dir is None:
            return

        try:
            self.project = ProjectConfig.find(self.project_dir, self.global_presets)
        except ConfigError as error:
            self.notify(str(error), severity="error", timeout=10)

    async def apply_settings(self, settings: Settings) -> None:
        self.settings = settings
        if settings.theme is not None and settings.theme in self.available_themes:
            self.theme = settings.theme
        await self.call(self.scheduler.reload_settings())

    async def call[T](self, request: Awaitable[T]) -> T | None:
        """Await a request to the process that runs jobs. On error, show it and return None."""
        try:
            return await request
        except ValueError as error:
            self.notify(str(error), severity="warning")
        except DaemonError as error:
            self.notify(str(error), severity="error", timeout=10)
        return None

    def action_show_jobs(self) -> None:
        self._open(JobsScreen())

    def action_new_job(self) -> None:
        self._open(NewJobScreen())

    def action_batch_jobs(self) -> None:
        """Open ``/batch``, with the project file read again, since the user may have just edited it."""
        self.reload_presets()
        if self.project is None or not self.project.jobs:
            where = self.project.path if self.project is not None else "kaze.toml or pyproject.toml"
            self.notify(f"No job template: add a [jobs.<name>] table to {where}.", severity="warning", timeout=10)
            return
        self._open(BatchScreen(self.project))

    def action_show_queues(self) -> None:
        self._open(QueuesScreen())

    def action_show_presets(self) -> None:
        self._open(PresetsScreen())

    def action_show_settings(self) -> None:
        self._open(SettingsScreen())

    def action_import_job(self) -> None:
        def load(text: str | None) -> None:
            if not text or not text.strip():
                return

            try:
                # Not self.presets: the job file's own project adds its presets, not the TUI's project.
                spec = load_job_file(Path(text.strip()).expanduser(), self.global_presets, self.adapters)
            except (ConfigError, OSError) as error:
                self.notify(str(error), severity="error", timeout=10)
                return

            async def add(queue: str | None) -> None:
                if queue is not None:
                    await self._add_imported_job(spec, queue.strip() or "default")

            queues = sorted({queue.name for queue in self.store.list_queues()} | {"default"})
            self.push_screen(PromptDialog("Queue", "default", suggester=SuggestFromList(queues)), add)

        prompt = PromptDialog("Job file to add (TOML)", suggester=PathSuggester(frozenset({".toml"})))
        self.push_screen(prompt, load)

    async def action_toggle_shutdown(self) -> None:
        enabled = not self.scheduler.shutdown_when_done
        if await self._set_shutdown(enabled=enabled):
            done = "The computer shuts down when all jobs are done." if enabled else "The computer stays on."
            self.notify(done)

    def action_toggle_keys(self) -> None:
        if self.screen.query(HelpPanel):
            self.action_hide_help_panel()
        else:
            self.action_show_help_panel()

    @override
    async def action_quit(self) -> None:
        running = self.scheduler.active_count
        if not running:
            await self._leave(stop_jobs=False)
            return

        async def answer(choice: str | None) -> None:
            if choice == "shutdown" and not await self._set_shutdown(enabled=True):
                return
            if choice in {"keep", "shutdown", "stop"}:
                await self._leave(stop_jobs=choice == "stop")

        choices = [
            ("Keep running in background", "keep"),
            ("Keep running, then shut down", "shutdown"),
            ("Stop jobs and quit", "stop"),
            ("Stay", "stay"),
        ]
        self.push_screen(ChoiceDialog(f"{running} job(s) are running.", choices), answer)

    async def confirm_missing_tools(self, missing: list[str], *, plural: bool) -> bool:
        """Ask before adding jobs whose tools were not found. Returns True to continue anyway."""
        word = "jobs" if plural else "job"
        question = (
            "These tools were not found:\n"
            + "\n".join(f"  {name}" for name in missing)
            + f"\nThe {word} will fail until you install them or set their path in Settings. Continue?"
        )
        return await self.push_screen_wait(ConfirmDialog(question, "Continue"))

    async def save_job_file_dialog(self, spec: JobSpec) -> bool:
        """
        Ask for a path and write ``spec`` as a job file. Must run in a worker.

        Returns True if the file was written.
        """
        default = spec.script.parent / f"{re.sub(r'[<>:"/\\|?*]', '_', spec.name)}.toml"
        prompt = PromptDialog(
            "Save the job as a file (TOML)",
            str(default),
            suggester=PathSuggester(frozenset({".toml"})),
        )
        text = await self.push_screen_wait(prompt)

        if not text or not text.strip():
            return False

        path = Path(text.strip()).expanduser()  # ruff: ignore[blocking-path-call-in-async-function]
        if not path.suffix:
            path = path.with_suffix(".toml")

        if path.exists() and not await self.push_screen_wait(
            ConfirmDialog(f"{path} already exists. Replace it?", "Replace")
        ):
            return False

        try:
            write_job_file(spec, path)
        except OSError as error:
            self.notify(f"Cannot write {path}: {error}", severity="error")
            return False

        self.notify(f"Saved {path}")
        return True

    def notify_paused_queue(self, queue: str) -> None:
        """Warn when a job was added to a paused queue, so it does not look stuck."""
        record = self.store.get_queue(queue)
        if record is not None and record.paused:
            self.notify(
                f"Queue '{queue}' is paused: the job will start when you resume it (Queues screen, p).",
                severity="warning",
                timeout=10,
            )

    def theme_color(self, token: str) -> str:
        """
        Resolve a theme variable (``$error``) to a color for Rich ``Text`` styles.

        Textual resolves ``$`` variables in CSS and markup, but Rich needs a real color.
        """
        return self.get_css_variables()[token.removeprefix("$")]

    def progress_bar(self, fraction: float, width: int) -> Text:
        fraction = min(max(fraction, 0.0), 1.0)
        halves = round(fraction * width * 2)
        full, half = divmod(halves, 2)
        filled = self.success_color if fraction >= 1.0 else self.theme_color("$primary")
        bar = Text()
        bar.append("━" * full + "╾" * half, style=filled)
        bar.append("─" * (width - full - half), style=self.theme_color("$panel-lighten-1"))
        return bar

    async def _add_imported_job(self, spec: JobSpec, queue: str) -> None:
        if (job_id := await self.call(self.scheduler.add_job(spec, queue))) is None:
            return

        self.notify(f"Job {job_id} ({spec.name}) added to queue {queue}.")
        self.notify_paused_queue(queue)

    async def _set_shutdown(self, *, enabled: bool) -> bool:
        await self.call(self.scheduler.set_shutdown_when_done(enabled=enabled))
        # The process sends the new state before its reply, so it is known here.
        return self.scheduler.shutdown_when_done == enabled

    async def _leave(self, *, stop_jobs: bool) -> None:
        self._quitting = True
        if stop_jobs:
            await self.call(self.scheduler.stop())
        await self.scheduler.close()
        self.exit()

    async def _stay_connected(self) -> None:
        """
        Connect to the process that runs jobs, and connect again when the connection is lost.

        If that process died, a new one starts. It resumes the interrupted jobs.
        """
        while not self._quitting:
            try:
                await self.scheduler.connect(start=True)
            except DaemonError as error:
                self.exit(return_code=1, message=f"error: {error}")
                return
            await self.scheduler.wait_closed()
            # Progress and the shutdown state are unknown until the events come again.
            self.live.clear()
            self.sub_title = ""
            if self._shutdown_started:
                # The process exits once it has started the shutdown: the connection is not lost.
                self._shutdown_started = False
            elif not self._quitting:
                self.notify(
                    "Lost the connection to the process that runs jobs. Connecting again...",
                    severity="warning",
                )

    def _on_scheduler_event(self, event: ControlEvent) -> None:
        if isinstance(event, ShutdownChanged):
            self._on_shutdown_changed(event.state)
            return

        self.live.apply(event)
        # The screen stack is empty while the app shuts down, for example after a crash.
        if self.screen_stack:
            self.screen.post_message(SchedulerUpdate(event))

    def _on_shutdown_changed(self, state: Shutdown) -> None:
        self.sub_title = SHUTDOWN_SUBTITLE if state is Shutdown.ARMED else ""
        if state is Shutdown.STARTED:
            self._shutdown_started = True
            self.notify(
                f"All jobs are done. The computer shuts down in {power.SHUTDOWN_DELAY} seconds. "
                f"`{power.cancel_command()}` cancels it.",
                severity="warning",
                timeout=power.SHUTDOWN_DELAY,
            )

    # Navigation: every command is an action, used by the menu and the palette
    def _open(self, screen: Screen[None]) -> None:
        while len(self.screen_stack) > 2 and not isinstance(self.screen, MainMenu):
            self.pop_screen()
        self.push_screen(screen)


def run_tui() -> int:
    paths = default_paths()
    settings = Settings.load(paths.settings_file)
    presets = load_presets(paths.presets_dir)
    worker = worker_path(paths.cache)
    with Store(paths.database, ADAPTERS) as store:
        app = KazeApp(paths, settings, presets, store, worker, project_dir=Path.cwd())
        app.run()
    return app.return_code or 0

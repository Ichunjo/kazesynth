from collections.abc import Callable
from typing import NamedTuple, cast, override

from textual.command import DiscoveryHit, Hit, Hits, Provider


class AppCommand(NamedTuple):
    name: str
    help: str
    action: str
    """Name of an ``action_*`` method on the app."""


COMMANDS: tuple[AppCommand, ...] = (
    AppCommand("jobs", "Jobs and their progress", "show_jobs"),
    AppCommand("new", "New job from a script", "new_job"),
    AppCommand("import", "Add a job file (TOML)", "import_job"),
    AppCommand("batch", "Add jobs from a project job template", "batch_jobs"),
    AppCommand("queues", "Queues: pause, concurrency, failure behavior", "show_queues"),
    AppCommand("presets", "Encoder presets", "show_presets"),
    AppCommand("settings", "Settings", "show_settings"),
    AppCommand("shutdown", "Shut down the computer when all jobs are done (on/off)", "toggle_shutdown"),
    AppCommand("quit", "Quit Kazé", "quit"),
)


class SlashCommands(Provider):
    @override
    async def discover(self) -> Hits:
        for command in COMMANDS:
            yield DiscoveryHit(f"/{command.name}", self._callback(command), help=command.help)

    @override
    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query.lstrip("/"))
        for command in COMMANDS:
            score = matcher.match(command.name)
            if score > 0:
                yield Hit(score, f"/{command.name}", self._callback(command), help=command.help)

    def _callback(self, command: AppCommand) -> Callable[[], object]:
        return cast("Callable[[], object]", getattr(self.app, f"action_{command.action}"))

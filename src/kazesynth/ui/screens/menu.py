import os
from collections import Counter
from typing import ClassVar, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.widgets import Footer, OptionList, Static
from textual.widgets.option_list import Option

from ...core.events import TaskOutput
from ..base import KazeScreen, SchedulerUpdate
from ..commands import COMMANDS

LOGO_WEST = """\
       ╭──╮
       ╰╴ │       ╭───╮    ╷   ╭╴   ╭────╮   ╶────╮   ╭────╴
──────────╯       ╰─╴ │    │  ╭╯    │    │       ╭╯   │
──────────────────────╯    ├──┤     ├────┤     ╭─╯    ├───╴
───────────────╮           │  ╰╮    │    │   ╭─╯      │
          ╭─╴  │           ╵   ╰╴   ╵    ╵   ╰────╴   ╰────╴
          ╰────╯"""

LOGO_LAND_OF_RISING_SUN = """\
       ╭──╮                  ╭─────────╮
       ╰╴ │       ╭───╮      │  ╶──╯   │
──────────╯       ╰─╴ │      │ ┌──┼──┐ │
──────────────────────╯      │ └──┼──┘ │
───────────────╮             │  ──┴─╲  │
          ╭─╴  │            ╭╯         ╰╮ ╷
          ╰────╯           ╶╯           ╰─╯"""


class MainMenu(KazeScreen):
    CSS_PATH = "menu.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [Binding("q", "app.quit", "Quit")]

    VERTICAL_BREAKPOINTS = [(0, "-short"), (30, "-tall")]  # ruff: ignore[mutable-class-default] - a ClassVar breaks Textual's type
    """Short terminals hide the logo, so the commands stay visible."""

    @override
    def compose(self) -> ComposeResult:
        with Vertical(id="menu"):
            yield Static(
                LOGO_LAND_OF_RISING_SUN if os.environ.get("KAZE_WEEB", "".lower()) in ["1", "true"] else LOGO_WEST,
                id="logo",
                markup=False,
            )
            yield Static(id="summary")
            yield OptionList(
                *[Option(f"/{command.name:<10} {command.help}", id=command.action) for command in COMMANDS],
                id="commands",
            )
        yield Footer()

    def on_mount(self) -> None:
        self._refresh_summary()

    def on_screen_resume(self) -> None:
        self._refresh_summary()

    def on_scheduler_update(self, message: SchedulerUpdate) -> None:
        if not isinstance(message.event, TaskOutput):  # progress does not change the counts
            self._refresh_summary()

    @override
    def action_back(self) -> None:
        """The menu is the bottom screen; there is nothing to go back to."""

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id is not None:
            self.app.call_later(getattr(self.kaze, f"action_{event.option.id}"))

    def _refresh_summary(self) -> None:
        counts = Counter(str(job.state) for job in self.kaze.store.list_jobs())
        parts = [f"{counts[state]} {state}" for state in ("running", "pending", "failed") if counts[state]]
        hint = "Press / for commands."
        self.query_one("#summary", Static).update((" · ".join(parts) + "  ·  " if parts else "No jobs.  ") + hint)

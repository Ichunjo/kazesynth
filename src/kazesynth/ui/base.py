from typing import ClassVar, cast

from textual.binding import Binding, BindingType
from textual.message import Message
from textual.screen import Screen

from ..core import SchedulerEvent

# ``app`` imports this module, so a plain import would be circular.
lazy from .app import KazeApp


class SchedulerUpdate(Message):
    """Posted to the visible screen for every scheduler event."""

    def __init__(self, event: SchedulerEvent) -> None:
        super().__init__()
        self.event = event


class KazeScreen(Screen[None]):
    """A section screen. ``escape`` goes back."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "back", "Back")]

    @property
    def kaze(self) -> KazeApp:
        return cast(KazeApp, self.app)

    def action_back(self) -> None:
        self.app.pop_screen()

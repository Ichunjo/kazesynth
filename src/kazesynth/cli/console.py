from rich.console import Console
from rich.text import Text

from ..model import State

out = Console(markup=False, emoji=False, highlight=False, soft_wrap=True)
err = Console(stderr=True, markup=False, emoji=False, highlight=False, soft_wrap=True)

STATE_STYLES: dict[str, str] = {
    State.RUNNING: "cyan",
    State.DONE: "green",
    State.FAILED: "red",
    State.CANCELLED: "yellow",
    "paused": "yellow",
}
"""Colors of job, task and queue states. Other states have no color."""


def styled_state(state: str, width: int = 0) -> Text:
    """A state word in its color, padded to ``width``."""
    return Text(state.ljust(width), STATE_STYLES.get(state, ""))


def warning(message: str) -> None:
    err.print(Text.assemble(("warning:", "yellow"), " ", message))


def error(message: str) -> None:
    err.print(Text.assemble(("error:", "bold red"), " ", message))

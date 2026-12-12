from rich.console import Console
from rich.text import Text

from ..core.model import State

out = Console(markup=False, emoji=False, highlight=False, soft_wrap=True)
err = Console(stderr=True, markup=False, emoji=False, highlight=False, soft_wrap=True)

STATE_STYLES: dict[str, str] = {
    State.RUNNING: "cyan",
    State.DONE: "green",
    State.FAILED: "red",
    State.CANCELLED: "yellow",
    "paused": "yellow",
}


def styled_state(state: str, width: int = 0) -> Text:
    return Text(state.ljust(width), STATE_STYLES.get(state, ""))


def styled_reason(state: str, reason: str) -> Text:
    return Text(reason, "red" if state == State.FAILED else "")


def styled_log_line(line: str) -> Text:
    if line.startswith("["):
        return Text(line, "dim")
    if line.startswith("=== "):
        word = line[4:].split(" ", 1)[0].removesuffix(":")
        text = Text(line, STATE_STYLES.get(word, ""))
        text.stylize("bold", 0, 4 + len(word))
        return text
    return Text(line)


def warning(message: str) -> None:
    err.print(Text.assemble(("warning:", "yellow"), " ", message))


def error(message: str) -> None:
    err.print(Text.assemble(("error:", "bold red"), " ", message))

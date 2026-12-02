import os
import shlex
from collections.abc import Iterable
from pathlib import Path
from typing import Any, ClassVar, cast, override

from rich.text import Text
from textual.app import App
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.screen import Screen
from textual.suggester import Suggester
from textual.widgets import DataTable

from ..scheduler import SchedulerEvent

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
        return cast("KazeApp", self.app)

    def action_back(self) -> None:
        self.app.pop_screen()


class PathSuggester(Suggester):
    """Completes file system paths. With ``suffixes``, only those files are offered (folders always are)."""

    def __init__(self, suffixes: frozenset[str] | None = None) -> None:
        super().__init__(use_cache=False, case_sensitive=True)
        self._suffixes = suffixes

    @override
    async def get_suggestion(self, value: str) -> str | None:
        if not value:
            return None
        if value.endswith(("/", "\\")):
            folder, prefix = Path(value), ""
        else:
            folder, prefix = Path(value).parent, Path(value).name
        try:
            entries = sorted(folder.iterdir(), key=lambda entry: entry.name.lower())
        except OSError:
            return None
        for entry in entries:
            if not entry.name.lower().startswith(prefix.lower()) or entry.name == prefix:
                continue
            is_dir = entry.is_dir()
            if is_dir or self._suffixes is None or entry.suffix.lower() in self._suffixes:
                return value[: len(value) - len(prefix)] + entry.name + (os.sep if is_dir else "")
        return None


def theme_color(app: App[Any], token: str) -> str:
    """
    Resolve a theme variable (``$error``) to a color for Rich ``Text`` styles.

    Textual resolves ``$`` variables in CSS and markup, but Rich needs a real color.
    """
    return app.get_css_variables()[token.removeprefix("$")]


def progress_bar(app: App[Any], fraction: float, width: int) -> Text:
    """A bar of ``width`` cells, filled to ``fraction`` (0 to 1), in the theme's colors."""
    fraction = min(max(fraction, 0.0), 1.0)
    halves = round(fraction * width * 2)
    full, half = divmod(halves, 2)
    filled = theme_color(app, "$success" if fraction >= 1.0 else "$primary")
    bar = Text()
    bar.append("━" * full + "╾" * half, style=filled)
    bar.append("─" * (width - full - half), style=theme_color(app, "$panel-lighten-1"))
    return bar


def selected_row_key(table: DataTable[Any]) -> str | None:
    """The key of the row under the cursor, or None if the table is empty."""
    if table.row_count == 0:
        return None
    row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
    return row_key.value


def unquote(text: str) -> str:
    """Strip spaces, then one pair of matching quotes around the whole text."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1].strip()
    return text


def parse_key_values(text: str, *, bare_true: bool) -> dict[str, str | bool]:
    """
    Parse one ``key=value`` per line.
    With ``bare_true``, a lone ``key`` means True.

    No quoting rules, so Windows paths work as typed.
    """
    result: dict[str, str | bool] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        if not key:
            raise ValueError(f"line {number}: missing name before '='")
        if not sep:
            if not bare_true:
                raise ValueError(f"line {number}: expected name=value")
            result[key] = True
        else:
            result[key] = value.strip()
    return result


def split_args(text: str) -> tuple[str, ...]:
    """
    Split free text into arguments, like a shell does.
    Raises ValueError when a quote is not closed.

    A backslash is a normal character, so Windows paths work as typed.
    """
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.escape = ""
    lexer.commenters = ""
    return tuple(lexer)


def join_args(args: Iterable[str], sep: str = "\n") -> str:
    """
    Write arguments quoted so that ``split_args`` gives them back.
    One per line by default.
    """
    return sep.join(_quote_arg(arg) for arg in args)


def _quote_arg(arg: str) -> str:
    if arg and not any(char.isspace() or char in "\"'" for char in arg):
        return arg
    if '"' not in arg:
        return f'"{arg}"'
    if "'" not in arg:
        return f"'{arg}'"
    # Both kinds of quotes: close the double quotes around each one and put it in single quotes.
    # Quoted parts next to each other form one argument.
    return '"' + arg.replace('"', '"\'"\'"') + '"'

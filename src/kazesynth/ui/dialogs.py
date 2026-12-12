import re
from pathlib import Path
from typing import Any, ClassVar, override

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.widgets import Button, Input, Label, OptionList, Select
from textual.widgets.option_list import Option

from ..config.jobfile import write_job_file
from ..core.model import ExtraInput, JobSpec, TrackMeta
from .base import PathSuggester, join_args, split_args, unquote


class ConfirmDialog(ModalScreen[bool]):
    CSS_PATH = "dialogs.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, message: str, confirm: str = "OK") -> None:
        super().__init__()
        self._message = message
        self._confirm = confirm

    @override
    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._message, classes="dialog-text")
            with Horizontal(classes="dialog-buttons"):
                yield Button(self._confirm, variant="primary", id="ok")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one(".dialog", Vertical).border_title = self._confirm
        self.query_one("#cancel", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "ok")

    def action_cancel(self) -> None:
        self.dismiss(False)


class PromptDialog(ModalScreen[str | None]):
    CSS_PATH = "dialogs.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, value: str = "", placeholder: str = "", suggester: Suggester | None = None) -> None:
        super().__init__()
        self._title = title
        self._value = value
        self._placeholder = placeholder
        self._suggester = suggester

    @override
    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._title, classes="dialog-text")
            yield Input(self._value, placeholder=self._placeholder, suggester=self._suggester, id="value")

    def on_mount(self) -> None:
        self.query_one(".dialog", Vertical).border_title = self._title

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceDialog(ModalScreen[str | None]):
    CSS_PATH = "dialogs.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, choices: list[tuple[str, str]]) -> None:
        super().__init__()
        self._title = title
        self._choices = choices

    @override
    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._title, classes="dialog-text")
            yield OptionList(*[Option(label, id=key) for label, key in self._choices], id="choices")

    def on_mount(self) -> None:
        self.query_one(".dialog", Vertical).border_title = self._title

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


_FLAG_CHOICES = [("mkvmerge decides", "auto"), ("yes", "yes"), ("no", "no")]


class ExtraInputDialog(ModalScreen[ExtraInput | None]):
    """Add or change one file that mkvmerge adds as it is."""

    CSS_PATH = "dialogs.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, extra: ExtraInput | None = None) -> None:
        super().__init__()
        self._title = title
        self._extra = extra

    @override
    def compose(self) -> ComposeResult:
        extra = self._extra or ExtraInput(Path())
        meta = extra.meta
        with VerticalScroll(classes="dialog"):
            yield Label("File (subtitles, chapters, another MKV…)")
            yield Input(str(extra.path) if self._extra else "", suggester=PathSuggester(), id="path")
            yield Label("Track ID in the file. The settings below apply to it.")
            yield Input(str(extra.track), restrict=r"[0-9]*", id="track")
            yield Label("Language (e.g. eng, jpn; empty: mkvmerge decides)")
            yield Input(meta.language or "", id="language")
            yield Label("Track name (empty: mkvmerge decides)")
            yield Input(meta.name or "", id="name")
            yield Label("Default track")
            yield Select(_FLAG_CHOICES, value=_flag_key(meta.default), allow_blank=False, id="default")
            yield Label("Forced track")
            yield Select(_FLAG_CHOICES, value=_flag_key(meta.forced), allow_blank=False, id="forced")
            yield Label('mkvmerge options for this file. Quote spaces: --sub-charset "0:UTF-8"')
            yield Input(join_args(extra.args, " "), id="args")
            with Horizontal(classes="dialog-buttons"):
                yield Button("OK", variant="primary", id="ok")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one(".dialog", VerticalScroll).border_title = self._title
        self.query_one("#path", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._submit()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self) -> None:
        text = unquote(self.query_one("#path", Input).value)
        path = Path(text).expanduser()
        if not text or not path.is_file():
            self.notify("Choose an existing file.", severity="error")
            return

        try:
            args = split_args(self.query_one("#args", Input).value)
        except ValueError as error:
            self.notify(f"mkvmerge options: {error}", severity="error")
            return

        meta = TrackMeta(
            language=self.query_one("#language", Input).value.strip() or None,
            name=self.query_one("#name", Input).value.strip() or None,
            default=_flag_value(self.query_one("#default", Select).value),
            forced=_flag_value(self.query_one("#forced", Select).value),
        )
        track = int(self.query_one("#track", Input).value or "0")
        self.dismiss(ExtraInput(path=path.resolve(), track=track, meta=meta, args=args))


def _flag_key(flag: bool | None) -> str:
    if flag is None:
        return "auto"
    return "yes" if flag else "no"


def _flag_value(key: object) -> bool | None:
    if key == "yes":
        return True
    if key == "no":
        return False
    return None


UNSAFE_FILE_CHARS = re.compile(r'[<>:"/\\|?*]')


async def save_job_file_dialog(app: App[Any], spec: JobSpec) -> bool:
    """
    Ask for a path and write ``spec`` as a job file. Must run in a worker.

    Returns True if the file was written.
    """

    default = spec.script.parent / f"{UNSAFE_FILE_CHARS.sub('_', spec.name)}.toml"
    prompt = PromptDialog("Save the job as a file (TOML)", str(default), suggester=PathSuggester(frozenset({".toml"})))
    text = await app.push_screen_wait(prompt)

    if not text or not text.strip():
        return False

    path = Path(text.strip()).expanduser()  # ruff: ignore[blocking-path-call-in-async-function]
    if not path.suffix:
        path = path.with_suffix(".toml")

    if path.exists() and not await app.push_screen_wait(
        ConfirmDialog(f"{path} already exists. Replace it?", "Replace")
    ):
        return False

    try:
        write_job_file(spec, path)
    except OSError as error:
        app.notify(f"Cannot write {path}: {error}", severity="error")
        return False

    app.notify(f"Saved {path}")
    return True

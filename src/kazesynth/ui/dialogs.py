import re
from pathlib import Path
from typing import Any, ClassVar, override

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.widgets import Button, Input, Label, OptionList
from textual.widgets.option_list import Option

from ..jobfile import write_job_file
from ..model import JobSpec
from .base import PathSuggester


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

    path = Path(text.strip()).expanduser()  # noqa: ASYNC240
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

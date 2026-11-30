from pathlib import Path
from typing import ClassVar, override

import textual
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.validation import Integer
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static, TextArea

from ...config import Settings, may_have_comments
from ...model import OnFailure
from ..base import KazeScreen, PathSuggester, parse_key_values
from ..dialogs import ConfirmDialog


class SettingsScreen(KazeScreen):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "back", "Back"), Binding("ctrl+s", "save", "Save")]

    @override
    def compose(self) -> ComposeResult:
        settings = self.kaze.settings
        tools = "\n".join(f"{tool}={path}" for tool, path in settings.tools.items())
        yield Header()
        with VerticalScroll(classes="form"):
            yield Static(Text(f"Settings  ·  {self.kaze.paths.settings_file}"), classes="title")
            yield Label("Theme (Textual built-ins; the / palette has a Theme command too — it applies at once)")
            yield Select(
                [(name, name) for name in sorted(self.app.available_themes)],
                value=self.kaze.theme,
                allow_blank=False,
                id="theme",
            )
            yield Label("Default Python (used when a script has no venv and none is remembered)")
            yield Input(str(settings.default_python or ""), id="default-python", suggester=PathSuggester())
            yield Label("On failure, for new queues")
            yield Select(
                [(str(item), str(item)) for item in OnFailure],
                value=str(settings.on_failure),
                allow_blank=False,
                id="on-failure",
            )
            yield Label("Maximum parallel jobs over all queues (0 = no limit)")
            yield Input(str(settings.max_parallel_jobs), id="max-parallel", validators=[Integer(minimum=0)])
            yield Label("Tool binaries: one tool=path per line (x265, x264, flac, opusenc, qaac, mkvmerge)")
            yield TextArea(tools, id="tools")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", variant="primary", id="save")
        yield Footer()

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.action_save()

    def on_select_changed(self, event: Select.Changed) -> None:
        # Preview the theme at once; saving is what persists it.
        if event.select.id == "theme" and isinstance(event.value, str) and event.value in self.app.available_themes:
            self.app.theme = event.value

    @textual.work(exclusive=True)
    async def action_save(self) -> None:
        max_parallel = self.query_one("#max-parallel", Input)
        on_failure = self.query_one("#on-failure", Select).value
        theme = self.query_one("#theme", Select).value

        try:
            tools = parse_key_values(self.query_one("#tools", TextArea).text, bare_true=False)
            limit = int(max_parallel.value)
            if limit < 0:
                raise ValueError("Maximum parallel jobs must be 0 or more")
        except ValueError as error:
            self.notify(str(error), severity="error")
            return
        if not isinstance(on_failure, str) or not isinstance(theme, str):
            return

        default_python = self.query_one("#default-python", Input).value.strip()
        settings = Settings(
            default_python=Path(default_python) if default_python else None,
            on_failure=OnFailure(on_failure),
            max_parallel_jobs=limit,
            tools={tool: str(path) for tool, path in tools.items()},
            theme=theme,
        )

        path = self.kaze.paths.settings_file
        question = f"{path} may contain comments. Saving rewrites the file and removes them. Save?"
        try:
            if may_have_comments(path) and not await self.app.push_screen_wait(ConfirmDialog(question, "Save")):
                return
            settings.save(path)
        except OSError as error:
            self.notify(f"Cannot save {path}: {error}", severity="error")
            return

        await self.kaze.apply_settings(settings)
        self.notify("Settings saved.")

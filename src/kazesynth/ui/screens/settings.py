"""The settings screen: edits ``settings.toml`` and applies it to the running app."""

from pathlib import Path
from typing import ClassVar, override

import textual
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.validation import Integer
from textual.widgets import Button, Checkbox, DataTable, Footer, Header, Input, Label, Select, Static

from ...adapters import mkvmerge
from ...config.settings import Settings
from ...config.toml_io import may_have_comments
from ...core.model import OnDone, OnFailure
from ..base import KazeScreen, PathSuggester, selected_row_key, theme_color, unquote
from ..dialogs import ConfirmDialog, PromptDialog


class SettingsScreen(KazeScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back"),
        Binding("ctrl+s", "save", "Save"),
        Binding("delete", "unset_tool", "Unset path"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._tools: dict[str, str] = {}

    @override
    def compose(self) -> ComposeResult:
        settings = self.kaze.settings
        self._tools = dict(settings.tools)

        yield Header()
        with VerticalScroll(classes="form"):
            yield Static(Text(f"Settings  ·  {self.kaze.paths.settings_file}"), classes="title")
            yield Label("Theme (Textual built-ins)")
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
            yield Label("On done, for new queues (the state of the queue after its last job)")
            yield Select(
                [(str(item), str(item)) for item in OnDone],
                value=str(settings.on_done),
                allow_blank=False,
                id="on-done",
            )
            yield Label("Maximum parallel jobs over all queues (0 = no limit)")
            yield Input(str(settings.max_parallel_jobs), id="max-parallel", validators=[Integer(minimum=0)])
            yield Checkbox(
                "Keep the computer awake while jobs run",
                value=settings.keep_awake,
                compact=True,
                id="keep-awake",
            )
            yield Label("Tool binaries (enter: change, delete: unset, so the tool is found in PATH)")
            yield DataTable(id="tools", cursor_type="row", zebra_stripes=True)
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", variant="primary", id="save")
        yield Footer()

    def on_mount(self) -> None:
        self._fill_table()

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.action_save()

    def on_select_changed(self, event: Select.Changed) -> None:
        # Preview the theme at once; saving is what persists it.
        if event.select.id == "theme" and isinstance(event.value, str) and event.value in self.app.available_themes:
            self.app.theme = event.value

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "tools" and event.row_key.value is not None:
            self._edit_tool(event.row_key.value)

    def action_unset_tool(self) -> None:
        table = self.query_one("#tools", DataTable)
        tool = selected_row_key(table)
        if self.focused is table and tool is not None:
            self._set_tool(tool, "")

    @textual.work(exclusive=True)
    async def action_save(self) -> None:
        max_parallel = self.query_one("#max-parallel", Input)
        on_failure = self.query_one("#on-failure", Select).value
        on_done = self.query_one("#on-done", Select).value
        theme = self.query_one("#theme", Select).value

        try:
            limit = int(max_parallel.value)
            if limit < 0:
                raise ValueError("Maximum parallel jobs must be 0 or more")
        except ValueError as error:
            self.notify(str(error), severity="error")
            return
        if not isinstance(on_failure, str) or not isinstance(on_done, str) or not isinstance(theme, str):
            return

        default_python = unquote(self.query_one("#default-python", Input).value)
        settings = Settings(
            default_python=Path(default_python) if default_python else None,
            on_failure=OnFailure(on_failure),
            on_done=OnDone(on_done),
            max_parallel_jobs=limit,
            tools=self._tools.copy(),
            theme=theme,
            keep_awake=self.query_one("#keep-awake", Checkbox).value,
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

    # Its own group, so an open dialog does not cancel a save, and a save does not cancel it.
    @textual.work(exclusive=True, group="edit-tool")
    async def _edit_tool(self, tool: str) -> None:
        title = f"Path to {tool}. Leave empty to find {self._default_binary(tool)} in PATH."
        dialog = PromptDialog(title, self._tools.get(tool, ""), suggester=PathSuggester())
        answer = await self.app.push_screen_wait(dialog)
        if answer is not None:
            self._set_tool(tool, answer)

    def _set_tool(self, tool: str, text: str) -> None:
        path = unquote(text)
        if path:
            self._tools[tool] = path
        else:
            self._tools.pop(tool, None)
        self._fill_table(cursor_row=self.query_one("#tools", DataTable).cursor_row)

    def _tool_names(self) -> list[str]:
        """The app's encoders and mkvmerge, then other names found in the settings file."""
        known = [*sorted(self.kaze.adapters), "mkvmerge"]
        return [*known, *sorted(set(self._tools) - set(known))]

    def _default_binary(self, tool: str) -> str:
        adapter = self.kaze.adapters.get(tool)
        if adapter is not None:
            return adapter.default_binary
        return mkvmerge.DEFAULT_BINARY if tool == "mkvmerge" else tool

    def _fill_table(self, cursor_row: int = 0) -> None:
        # Checked with the paths on screen, not the saved ones, so a fix shows at once.
        settings = Settings(tools=self._tools)
        rows: list[tuple[str, Text, Text]] = []
        for tool in self._tool_names():
            default = self._default_binary(tool)
            path = self._tools.get(tool)
            path_cell = Text(path) if path else Text(f"{default} in PATH", style="dim italic")
            if settings.resolve_binary(tool, default) is None:
                status = Text("not found", style=theme_color(self.app, "$error"))
            else:
                status = Text("found", style=theme_color(self.app, "$success"))
            rows.append((tool, path_cell, status))

        # Fixed widths, measured here. DataTable measures automatic widths later, when it is idle.
        # A repaint before that draws (and caches) the rows with the old widths.
        table = self.query_one("#tools", DataTable)
        table.clear(columns=True)
        table.add_column("Tool", key="tool", width=max([4, *(len(tool) for tool, _path, _status in rows)]))
        table.add_column("Path", key="path", width=max([4, *(path.cell_len for _tool, path, _status in rows)]))
        table.add_column("Status", key="status", width=9)
        for tool, path_cell, status in rows:
            table.add_row(Text(tool), path_cell, status, key=tool)
        table.move_cursor(row=cursor_row)

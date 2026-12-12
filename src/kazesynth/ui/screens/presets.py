import math
from typing import ClassVar, override

import textual
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static, TextArea
from textual.widgets.data_table import ColumnKey

from ...adapters import ADAPTERS, OptionKind, OptionSpec, OptionValue, options_to_args
from ...config.presets import preset_path, save_preset
from ...config.toml_io import may_have_comments
from ...core.exception import ConfigError
from ...core.model import EncoderSettings
from ..base import KazeScreen, join_args, selected_row_key, split_args, unquote
from ..dialogs import ChoiceDialog, ConfirmDialog, PromptDialog

OTHER_VALUE = "other"
ARGS_WIDTH = 50


class PresetsScreen(KazeScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back"),
        Binding("n", "new_preset", "New"),
        Binding("e", "edit_preset", "Edit"),
        Binding("c", "copy_preset", "Copy"),
        Binding("x", "delete_preset", "Delete"),
    ]

    @override
    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="presets-title", classes="title")
        yield DataTable(id="presets", cursor_type="row", zebra_stripes=True)
        # A Static alone does not scroll when it is taller than its max-height.
        panel = VerticalScroll(id="preset-args")
        panel.border_title = "Arguments"
        with panel:
            yield Static(id="preset-args-text")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#presets", DataTable)
        table.add_column("Name", key="name")
        table.add_column("Source", key="source")
        table.add_column("Tool", key="tool")
        table.add_column("Arguments", key="args", width=ARGS_WIDTH)
        self.refresh_view()

    def on_screen_resume(self) -> None:
        self.kaze.reload_presets()
        self.refresh_view()

    def refresh_view(self) -> None:
        title = f"Presets  ·  {self.kaze.paths.presets_dir}"
        if self.kaze.project is not None:
            title += f"  ·  project: {self.kaze.project.path}"
        self.query_one("#presets-title", Static).update(Text(title))

        table = self.query_one("#presets", DataTable)
        selected, row = self._selected(), table.cursor_row
        table.clear()
        for name, preset in sorted(self.kaze.presets.items()):
            args = Text(" ".join(_preset_args(preset)), overflow="ellipsis", no_wrap=True)
            table.add_row(Text(name), self._source(name), preset.tool, args, key=name)
        if selected in self.kaze.presets:
            row = table.get_row_index(selected)
        table.move_cursor(row=row)
        # The first row sends a highlight event, but an empty table sends none.
        # Without this, the panel would keep showing a deleted preset.
        self._show_args()

    def action_new_preset(self) -> None:
        self.app.push_screen(PresetEditScreen(None))

    def action_edit_preset(self) -> None:
        name = self._selected()
        if name is not None and not self._refuse_project_preset(name):
            self.app.push_screen(PresetEditScreen(name))

    def action_copy_preset(self) -> None:
        name = self._selected()
        if name is not None:
            self.app.push_screen(PresetEditScreen(None, copy_of=name))

    def on_data_table_row_selected(self, _event: DataTable.RowSelected) -> None:
        self.action_edit_preset()

    def on_data_table_row_highlighted(self, _event: DataTable.RowHighlighted) -> None:
        self._show_args()

    def action_delete_preset(self) -> None:
        name = self._selected()
        if name is None or self._refuse_project_preset(name):
            return
        # Not preset_path(): it rejects file names that load_presets accepts.
        path = self.kaze.paths.presets_dir / f"{name}.toml"

        def delete(confirmed: bool | None) -> None:
            if not confirmed:
                return
            try:
                path.unlink(missing_ok=True)
            except OSError as error:
                self.notify(f"Cannot delete {path}: {error}", severity="error")
            self.kaze.reload_presets()
            self.refresh_view()

        self.app.push_screen(ConfirmDialog(f"Delete preset {name!r}?\nThis deletes {path}.", "Delete"), delete)

    def _selected(self) -> str | None:
        return selected_row_key(self.query_one("#presets", DataTable))

    def _source(self, name: str) -> str:
        project = self.kaze.project
        if project is None or name not in project.presets:
            return "global"

        parts = ["project"]
        if name in self.kaze.global_presets:
            parts.append("hides global")
        if name in project.bases:
            parts.append(f"based on {project.bases[name]}")

        return ", ".join(parts)

    def _refuse_project_preset(self, name: str) -> bool:
        """Kazé never writes to a project file. Return True, with a message, for a project preset."""
        project = self.kaze.project
        if project is None or name not in project.presets:
            return False

        self.notify(f"Preset {name!r} comes from {project.path}. Change it in that file.", severity="warning")
        return True

    def _show_args(self) -> None:
        name = self._selected()
        preset = self.kaze.presets.get(name) if name is not None else None
        args = _preset_args(preset) if preset is not None else []
        if preset is not None and not args:
            text = Text("No arguments: the tool uses its own defaults.", style="dim italic")
        else:
            text = Text(" ".join(args))
        self.query_one("#preset-args-text", Static).update(text)
        self.query_one("#preset-args", VerticalScroll).scroll_home(animate=False)


class PresetEditScreen(KazeScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Cancel"),
        Binding("ctrl+s", "save", "Save"),
        Binding("delete", "unset_option", "Unset option"),
    ]

    def __init__(self, name: str | None, copy_of: str | None = None) -> None:
        super().__init__()
        self._name = name
        self._copy_of = None if name else copy_of
        self._tool = ""
        self._values: dict[str, OptionValue] = {}

    @override
    def compose(self) -> ComposeResult:
        source = self._name or self._copy_of
        # An edit saves the global file, so it starts from the global preset, even if a project preset hides it.
        # A copy starts from the preset the list shows.
        presets = self.kaze.global_presets if self._name else self.kaze.presets
        preset = presets.get(source) if source else None
        tools = [(name, name) for name in sorted(ADAPTERS)]

        self._tool = preset.tool if preset else "x265"

        extra: list[str] = []
        if preset is None:
            self._values = _defaults(self._tool)
        else:
            # Options without a row (from older presets or hand-edited files) become extra
            # arguments. They go before the old extra arguments, as they did at run time.
            names = {spec.name for spec in _known_options(self._tool)}
            other: dict[str, OptionValue] = {}
            for key, value in preset.options.items():
                (self._values if key in names else other)[key] = value
            extra = [*options_to_args(other), *preset.extra_args]
        yield Header()
        with VerticalScroll(classes="form"):
            if self._name:
                title, name = f"Edit preset {self._name}", self._name
            elif preset is not None:
                title, name = f"New preset (copy of {self._copy_of})", f"{self._copy_of}-copy"
            else:
                title, name = "New preset", ""
            yield Static(Text(title), classes="title")
            yield Label("Name (letters, digits, . _ -)")
            yield Input(name, id="name", disabled=self._name is not None)
            yield Label("Tool")
            yield Select(tools, value=self._tool, allow_blank=False, id="tool")
            yield Label("Binary (empty: settings [tools], then PATH)")
            yield Input((preset.binary or "") if preset else "", id="binary")
            yield Label("Options (enter: change, delete: unset, so the tool uses its own default)", id="known-label")
            yield DataTable(id="known", cursor_type="row", zebra_stripes=True)
            # The description of the row under the cursor. Kept out of the table, so the
            # table stays narrow and long descriptions can wrap.
            yield Static(id="option-help")
            yield Label('Extra arguments, after the options above. Quote spaces: --qpfile "C:\\my files\\q.txt"')
            yield TextArea(join_args(extra), id="extra")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save", variant="primary", id="save")
                yield Button("Cancel", id="cancel")
        yield Footer()

    def on_mount(self) -> None:
        self._fill_table()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.action_save()
        else:
            self.action_back()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "tool" or not isinstance(event.value, str) or event.value == self._tool:
            return
        self._tool = event.value
        self._values = _defaults(self._tool)
        self._fill_table()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "known" and event.row_key.value is not None:
            self._edit_option(event.row_key.value)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "known" and event.row_key.value is not None:
            self._show_help(event.row_key.value)

    def action_unset_option(self) -> None:
        table = self.query_one("#known", DataTable)
        name = selected_row_key(table)
        if self.focused is table and name is not None:
            self._set_option(name, None)

    @textual.work(exclusive=True)
    async def action_save(self) -> None:
        name = self.query_one("#name", Input).value.strip()
        tool = self.query_one("#tool", Select).value
        try:
            path = preset_path(self.kaze.paths.presets_dir, name)
        except ConfigError as error:
            self.notify(str(error), severity="error")
            return
        if not isinstance(tool, str):
            return
        try:
            extra_args = split_args(self.query_one("#extra", TextArea).text)
        except ValueError as error:
            self.notify(f"Extra arguments: {error}", severity="error")
            return
        known = _known_options(self._tool)
        options = {spec.name: self._values[spec.name] for spec in known if spec.name in self._values}
        preset = EncoderSettings(
            tool=tool,
            binary=unquote(self.query_one("#binary", Input).value) or None,
            options=options,
            extra_args=extra_args,
        )

        try:
            question = None
            if self._name is None and path.exists():
                question = f"A preset named {name!r} already exists. Replace it?"
            elif may_have_comments(path):
                question = f"{path} may contain comments. Saving rewrites the file and removes them. Save?"
            if question and not await self.app.push_screen_wait(ConfirmDialog(question, "Save")):
                return
            save_preset(self.kaze.paths.presets_dir, name, preset)
        except OSError as error:
            self.notify(f"Cannot save {path}: {error}", severity="error")
            return
        self.kaze.reload_presets()
        self.notify(f"Preset {name!r} saved.")
        self.app.pop_screen()

    # Its own group, so an open dialog does not cancel a save, and a save does not cancel it.
    @textual.work(exclusive=True, group="edit-option")
    async def _edit_option(self, name: str) -> None:
        """Change one known option: a bool flips, a choice opens a list, the rest asks for text."""
        spec = self._spec(name)
        current = self._values.get(name)
        if spec.kind is OptionKind.BOOL and (current is None or isinstance(current, bool)):
            self._set_option(name, current is not True)
            return

        if spec.choices:
            items = [(_choice_text(spec, value), str(index)) for index, (value, _label) in enumerate(spec.choices)]
            items.append(("Other value…", OTHER_VALUE))
            picked = await self.app.push_screen_wait(ChoiceDialog(f"{spec.name}: {spec.help}", items))
            if picked is None:
                return
            if picked != OTHER_VALUE:
                self._set_option(name, spec.choices[int(picked)][0])
                return

        text = "" if current is None else _value_text(current)
        title = f"{spec.name} ({spec.kind}): {spec.help}. Leave empty to unset."
        answer = await self.app.push_screen_wait(PromptDialog(title, text))
        if answer is None:
            return

        try:
            self._set_option(name, _parse_value(spec, answer.strip()))
        except ValueError as error:
            self.notify(str(error), severity="error")

    def _spec(self, name: str) -> OptionSpec:
        return next(spec for spec in _known_options(self._tool) if spec.name == name)

    def _set_option(self, name: str, value: OptionValue) -> None:
        if value is None:
            self._values.pop(name, None)
        else:
            self._values[name] = value

        cell = self._value_cell(self._spec(name))
        table = self.query_one("#known", DataTable)

        if cell.cell_len > table.columns[ColumnKey("value")].width:
            self._fill_table(cursor_row=table.cursor_row)
        else:
            table.update_cell(name, "value", cell)

    def _fill_table(self, cursor_row: int = 0) -> None:
        known = _known_options(self._tool)
        cells = [(spec, self._value_cell(spec)) for spec in known]
        table = self.query_one("#known", DataTable)

        # Fixed widths, measured here. DataTable measures automatic widths later, when it is
        # idle. A repaint before that draws (and caches) the rows with the old widths.
        table.clear(columns=True)
        table.add_column("Option", key="name", width=max([6, *(len(spec.name) for spec in known)]))
        table.add_column("Value", key="value", width=max([5, *(cell.cell_len for _spec, cell in cells)]))
        for spec, cell in cells:
            table.add_row(Text(spec.name), cell, key=spec.name)
        table.move_cursor(row=cursor_row)

        # Tools without known options only have the extra arguments.
        for widget in (table, self.query_one("#known-label", Label), self.query_one("#option-help", Static)):
            widget.display = bool(known)
        if known:
            self._show_help(known[min(cursor_row, len(known) - 1)].name)

    def _show_help(self, name: str) -> None:
        spec = self._spec(name)
        self.query_one("#option-help", Static).update(Text(f"{spec.name}: {spec.help}"))

    def _value_cell(self, spec: OptionSpec) -> Text:
        value = self._values.get(spec.name)
        if value is None:
            return Text("unset", style="dim italic")
        return Text(_choice_text(spec, value))


def _preset_args(preset: EncoderSettings) -> list[str]:
    return [*options_to_args(preset.options, _known_options(preset.tool)), *preset.extra_args]


def _known_options(tool: str) -> tuple[OptionSpec, ...]:
    adapter = ADAPTERS.get(tool)
    return adapter.known_options if adapter else ()


def _defaults(tool: str) -> dict[str, OptionValue]:
    adapter = ADAPTERS.get(tool)
    return adapter.recommended_options() if adapter else {}


def _value_text(value: OptionValue) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _choice_text(spec: OptionSpec, value: OptionValue) -> str:
    for choice, label in spec.choices:
        # The type check keeps True from matching the choice 1.
        if label and choice == value and type(choice) is type(value):
            return f"{_value_text(value)} · {label}"
    return _value_text(value)


def _parse_value(spec: OptionSpec, text: str) -> OptionValue:
    if not text:
        return None
    match spec.kind:
        case OptionKind.INT:
            try:
                return int(text)
            except ValueError:
                raise ValueError(f"{spec.name} must be a whole number, got {text!r}") from None
        case OptionKind.FLOAT:
            try:
                number = float(text)
            except ValueError:
                number = math.nan
            if not math.isfinite(number):
                raise ValueError(f"{spec.name} must be a number, got {text!r}")
            return number
        case OptionKind.BOOL:
            if text not in {"true", "false"}:
                raise ValueError(f"{spec.name} must be true or false, got {text!r}")
            return text == "true"
        case OptionKind.TEXT:
            return text

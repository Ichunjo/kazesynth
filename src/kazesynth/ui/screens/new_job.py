import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, override

import textual
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import (
    Button,
    Checkbox,
    ContentSwitcher,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    LoadingIndicator,
    OptionList,
    Select,
    Static,
    TextArea,
)
from textual.widgets.option_list import Option

from kazesynth_worker.protocol import NodeInfo

from ...adapters import mkvmerge
from ...config.tools import missing_tools
from ...core.exception import DaemonError
from ...core.model import RAW_FOLDER, EncoderSettings, ExtraInput, JobRecord, JobSpec, MuxSpec, TrackMeta, TrackSpec
from ...run import envs
from ...run.envs import EnvironmentInfo
from ...run.workerio import WorkerError, find_output, probe
from ..base import (
    KazeScreen,
    PathSuggester,
    join_args,
    parse_key_values,
    selected_row_key,
    split_args,
    theme_color,
    unquote,
)
from ..dialogs import ChoiceDialog, ConfirmDialog, ExtraInputDialog, PromptDialog, save_job_file_dialog

_STEPS = ("step-script", "step-python", "step-nodes", "step-output")
_NODE_ACTIONS = frozenset({"toggle_node", "pick_encoder", "set_language"})
_DEFAULT_TOOL = {"video": "x265", "audio": "flac"}


@dataclass(slots=True)
class _Candidate:
    python: Path
    source: str
    info: EnvironmentInfo | None = None
    error: str | None = None

    def prompt(self, app: App[Any]) -> Text:
        if self.info is not None:
            status = Text(
                f"Python {self.info.python_version} · VapourSynth {self.info.vapoursynth_version}",
                theme_color(app, "$success"),
            )
        elif self.error is not None:
            status = Text("error: " + self.error.strip().splitlines()[-1], theme_color(app, "$error"))
        else:
            status = Text("checking…", "dim")
        return Text.assemble(str(self.python), "\n  ", (self.source, "dim"), " — ", status)


@dataclass(slots=True)
class _NodeChoice:
    use: bool
    encoder: EncoderSettings
    encoder_label: str
    meta: TrackMeta = field(default_factory=TrackMeta)
    """Only the language is editable here. Name, default and forced are kept as they are."""
    track: TrackSpec | None = None
    """The edited job's track for this output. Its node ("last", for example) and output path are kept."""


def describe_node(node: NodeInfo) -> str:
    if node["kind"] == "audio":
        return (
            f"{node['channels']} ch, {node['sample_rate']} Hz, {node['bits']}-bit {node['sample_type']}, "
            f"{node['num_samples']} samples"
        )
    return (
        f"{node['width']}x{node['height']} {node['format']}, {node['fps_num']}/{node['fps_den']} fps, "
        f"{node['num_frames']} frames"
    )


def node_problem(node: NodeInfo) -> str | None:
    return node["y4m_problem"] if node["kind"] == "video" else None


class NewJobScreen(KazeScreen):
    CSS_PATH = "new_job.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back"),
        Binding("space", "toggle_node", "Use/skip"),
        Binding("e", "pick_encoder", "Encoder"),
        Binding("l", "set_language", "Language"),
        Binding("a", "add_extra", "Add mux file"),
        Binding("delete", "remove_extra", "Remove mux file"),
    ]

    def __init__(self, edit: JobRecord | None = None) -> None:
        super().__init__()
        self._edit = edit
        self._output_filled = False
        self._output_defaults: tuple[str, str, str, str] | None = None
        """Name, folder, MKV name and work folder as prefilled; unchanged means "keep the job's paths"."""
        self._step = _STEPS[0]
        self._script: Path | None = None
        self._args: dict[str, str] = {}
        self._candidates: list[_Candidate] = []
        self._python: Path | None = None
        self._outputs: dict[int, NodeInfo] = {}
        self._choices: dict[int, _NodeChoice] = {}
        self._extras: list[ExtraInput] = []
        """Files that mkvmerge adds as they are. Kept when muxing is turned off and on again."""

    @override
    def compose(self) -> ComposeResult:
        queue = self._edit.queue if self._edit else "default"
        queues = sorted({q.name for q in self.kaze.store.list_queues()} | {"default", queue})
        yield Header()
        yield Static(f"Edit job {self._edit.id}" if self._edit else "New job", classes="title")
        with ContentSwitcher(initial=_STEPS[0], id="steps"):
            with VerticalScroll(id="step-script", classes="form"):
                yield Label("1/4  Script")
                yield Input(
                    placeholder="Path to a .vpy script (Right arrow accepts a completion)",
                    suggester=PathSuggester(frozenset({".vpy", ".py"})),
                    id="script",
                )
                yield Label("Script arguments: one name=value per line (like vspipe --arg)")
                yield TextArea(id="args")
                yield Button("Next", variant="primary", id="script-next")
            with VerticalScroll(id="step-python", classes="form"):
                yield Label("2/4  Python interpreter: select the one that runs this script (Enter)")
                yield OptionList(id="pythons")
                yield Label("Other interpreter: type a path and press Enter")
                yield Input(placeholder="Path to python.exe", suggester=PathSuggester(), id="python-other")
                yield Button("Next", variant="primary", id="python-next")
            with VerticalScroll(id="step-nodes", classes="form"):
                yield Label("3/4  Outputs:")
                yield Static(id="nodes-status")
                yield LoadingIndicator(id="probing")
                yield DataTable(id="nodes", cursor_type="row", zebra_stripes=True)
                yield Static(id="node-details")
                yield Button("Next", variant="primary", id="nodes-next")
            with VerticalScroll(id="step-output", classes="form"):
                yield Label("4/4  Output  ·  Enter in a field = add the job")
                yield Label("Job name")
                yield Input(id="name")
                yield Label("Output folder")
                yield Input(suggester=PathSuggester(frozenset()), id="folder")
                yield Checkbox("Mux the tracks into an MKV file", value=True, compact=True, id="mux")
                yield Label("MKV file name (empty: <job name>.mkv)")
                yield Input(id="mux-name")
                yield Label(f"Folder of the encoded tracks when muxing (empty: {RAW_FOLDER} in the output folder)")
                yield Input(suggester=PathSuggester(frozenset()), id="work-folder")
                yield Checkbox("Keep the encoded tracks after muxing", value=True, compact=True, id="keep")
                yield Label("Chapter file (XML or OGM text; empty: none)")
                yield Input(suggester=PathSuggester(frozenset({".xml", ".txt", ".ogm"})), id="chapters")
                yield Label('Attachments: files or patterns, separated by spaces. Quote spaces: "D:\\ep 01\\fonts\\*"')
                yield Input(id="attachments")
                yield Label("Other mkvmerge options for the whole MKV, e.g. --no-date")
                yield Input(id="mux-args")
                yield Label("Other files to mux as they are:")
                yield DataTable(id="extras", cursor_type="row", zebra_stripes=True)
                yield Static("No files", id="extras-empty")
                yield Button("Add file…", id="add-extra")
                yield Label("Queue")
                yield Select([(name, name) for name in queues], value=queue, allow_blank=False, id="queue")
                with Horizontal(classes="dialog-buttons"):
                    yield Button("Save job" if self._edit else "Add job", variant="primary", id="add")
                    yield Button("Save as job file…", id="save-file")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#nodes", DataTable)
        for label, key in (("Use", "use"), ("Node", "node"), ("Kind", "kind"), ("Details", "details")):
            table.add_column(label, key=key)
        table.add_column("Encoder", key="encoder")
        table.add_column("Language", key="language")
        extras = self.query_one("#extras", DataTable)
        for label in ("File", "Track", "Language", "Name", "Flags", "mkvmerge options"):
            extras.add_column(label)
        if self._edit is not None:
            spec = self._edit.spec
            self.query_one("#script", Input).value = str(spec.script)
            self.query_one("#args", TextArea).text = "\n".join(f"{k}={v}" for k, v in spec.script_args.items())
        self.query_one("#script", Input).focus()

    # Navigation
    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in _NODE_ACTIONS:
            return self._step == "step-nodes" and bool(self._outputs)
        if action == "add_extra":
            return self._step == "step-output"
        if action == "remove_extra":
            extras = self.query_one("#extras", DataTable)
            return self._step == "step-output" and self.focused is extras and extras.row_count > 0
        return True

    @override
    def action_back(self) -> None:
        index = _STEPS.index(self._step)
        self.workers.cancel_group(self, "probe")
        if index == 0:
            self.app.pop_screen()
        else:
            self._show(_STEPS[index - 1])

    def on_button_pressed(self, event: Button.Pressed) -> None:
        match event.button.id:
            case "script-next":
                self._submit_script()
            case "python-next":
                self._choose_highlighted_python()
            case "nodes-next":
                self._submit_nodes()
            case "add-extra":
                self.action_add_extra()
            case "add":
                self._add_job()
            case "save-file":
                self._save_job_file()
            case _:
                pass

    def on_input_submitted(self, event: Input.Submitted) -> None:
        match event.input.id:
            case "script":
                self._submit_script()
            case "python-other" if unquote(event.value):
                self._add_candidate(Path(unquote(event.value)).expanduser(), "entered by you")
                event.input.value = ""
            case "name" | "folder" | "mux-name" | "work-folder" | "chapters" | "attachments" | "mux-args":
                self._add_job()
            case _:
                pass

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        match event.data_table.id:
            case "nodes" if self._step == "step-nodes":
                self._submit_nodes()
            case "extras" if event.row_key.value is not None:
                self._edit_extra(int(event.row_key.value))
            case _:
                pass

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "nodes":
            self._show_node_details()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option.id is not None:
            self._choose_python(int(event.option.id))

    def action_toggle_node(self) -> None:
        index = self._usable_node()
        if index is None:
            return
        self._choices[index].use = not self._choices[index].use
        self._update_node_row(index)

    def action_pick_encoder(self) -> None:
        index = self._usable_node()
        if index is None:
            return

        def apply(key: str | None) -> None:
            if key is not None:
                self._apply_encoder(self._choices[index], key)
                self._update_node_row(index)

        kind = self._outputs[index]["kind"]
        self.app.push_screen(ChoiceDialog(f"Encoder for output {index} ({kind})", self._encoder_choices(kind)), apply)

    def action_set_language(self) -> None:
        index = self._usable_node()
        if index is None:
            return

        def apply(value: str | None) -> None:
            if value is not None:
                choice = self._choices[index]
                choice.meta = choice.meta._replace(language=value.strip() or None)
                self._update_node_row(index)

        current = self._choices[index].meta.language or ""
        self.app.push_screen(PromptDialog(f"Language of output {index} (e.g. jpn, eng; empty: none)", current), apply)

    def action_add_extra(self) -> None:
        def apply(extra: ExtraInput | None) -> None:
            if extra is not None:
                self._extras.append(extra)
                self._fill_extras(len(self._extras) - 1)

        self.app.push_screen(ExtraInputDialog("Add a file to the mux"), apply)

    def action_remove_extra(self) -> None:
        key = selected_row_key(self.query_one("#extras", DataTable))
        if key is None:
            return
        index = int(key)
        del self._extras[index]
        self._fill_extras(index)

    def build_spec(self) -> JobSpec:
        """
        Build the job from the wizard's fields.
        Raises ValueError when a field cannot be read.
        """
        assert self._script is not None
        assert self._python is not None
        raw = (
            self.query_one("#name", Input).value.strip(),
            unquote(self.query_one("#folder", Input).value),
            self.query_one("#mux-name", Input).value.strip(),
            unquote(self.query_one("#work-folder", Input).value),
        )
        name = raw[0] or self._script.stem
        folder = Path(raw[1] or self._script.parent).expanduser().resolve()
        muxed = self.query_one("#mux", Checkbox).value
        # A relative work folder starts at the output folder. Without a mux, the tracks are the result.
        track_folder = (folder / Path(raw[3] or RAW_FOLDER).expanduser()).resolve() if muxed else folder
        original = self._edit.spec if self._edit else None
        # When editing, unchanged name, folders, MKV name and mux keep the job's own paths,
        # which may come from a job file with custom names.
        keep_paths = original is not None and raw == self._output_defaults and muxed == (original.mux is not None)

        tracks: list[TrackSpec] = []
        for index, choice in sorted(self._choices.items()):
            if not choice.use:
                continue
            default = track_folder / f"{name}_{index}{self.kaze.adapters[choice.encoder.tool].extension}"
            output = choice.track.output if keep_paths and choice.track else default
            node = choice.track.node if choice.track else index
            tracks.append(TrackSpec(node=node, encoder=choice.encoder, output=output, meta=choice.meta))

        mux = None
        if muxed:
            old_mux = original.mux if original else None
            output = folder / (raw[2] or f"{name}.mkv")
            if keep_paths and old_mux is not None:
                output = old_mux.output

            title = name
            if old_mux is not None and original is not None and old_mux.title != original.name:
                title = old_mux.title or name

            try:
                extra_args = split_args(self.query_one("#mux-args", Input).value)
            except ValueError as error:
                raise ValueError(f"mkvmerge options: {error}") from error

            mux = MuxSpec(
                output=output,
                title=title,
                keep_intermediates=self.query_one("#keep", Checkbox).value,
                extra_inputs=tuple(self._extras),
                extra_args=extra_args,
                chapters=self._chapters(),
                attachments=self._attachments(),
            )
        return JobSpec(
            name=name,
            script=self._script,
            tracks=tuple(tracks),
            python=self._python,
            script_args=dict(self._args),
            mux=mux,
        )

    def _show(self, step: str) -> None:
        self._step = step
        self.query_one("#steps", ContentSwitcher).current = step
        self.refresh_bindings()
        focus = {"step-script": "#script", "step-python": "#pythons", "step-nodes": "#nodes", "step-output": "#name"}
        self.query_one(focus[step]).focus()

    # Step 1: script

    def _submit_script(self) -> None:
        text = unquote(self.query_one("#script", Input).value)
        script = Path(text).expanduser()
        if not text or not script.is_file():
            self.notify("Choose an existing script file.", severity="error")
            return
        try:
            args = parse_key_values(self.query_one("#args", TextArea).text, bare_true=False)
        except ValueError as error:
            self.notify(f"Script arguments: {error}", severity="error")
            return
        self._script = script.resolve()
        self._args = {key: str(value) for key, value in args.items()}
        self._load_candidates(self._script)
        self._show("step-python")

    # Step 2: interpreter

    def _load_candidates(self, script: Path) -> None:
        found = [(candidate.python, candidate.source) for candidate in envs.find_candidates(script)]
        if self._edit is not None and self._edit.spec.python is not None:
            found.insert(0, (self._edit.spec.python, "set in this job"))
        remembered = self.kaze.store.interpreter_for(script.parent)
        if remembered is not None:
            found.append((remembered, "last used for this folder"))
        if self.kaze.settings.default_python is not None:
            found.append((self.kaze.settings.default_python, "default_python setting"))

        self._candidates = []
        self.query_one("#pythons", OptionList).clear_options()
        seen: set[Path] = set()
        for python, source in found:
            if python.resolve() not in seen:
                seen.add(python.resolve())
                self._add_candidate(python, source)
        if self._candidates:
            self.query_one("#pythons", OptionList).highlighted = 0
        else:
            self.notify("No interpreter found. Enter the path of one below.", severity="warning")
            self.query_one("#python-other", Input).focus()

    def _add_candidate(self, python: Path, source: str) -> None:
        candidate = _Candidate(python, source)
        self._candidates.append(candidate)
        index = len(self._candidates) - 1
        self.query_one("#pythons", OptionList).add_option(Option(candidate.prompt(self.kaze), id=str(index)))
        self._validate(index)

    @textual.work(group="validate")
    async def _validate(self, index: int) -> None:
        candidate = self._candidates[index]
        try:
            candidate.info = await envs.validate(candidate.python, self.kaze.worker)
        except WorkerError as error:
            candidate.error = str(error)
        self.query_one("#pythons", OptionList).replace_option_prompt(str(index), candidate.prompt(self.kaze))

    def _choose_highlighted_python(self) -> None:
        highlighted = self.query_one("#pythons", OptionList).highlighted
        if highlighted is None:
            self.notify("Select an interpreter first.", severity="warning")
            return
        self._choose_python(highlighted)

    def _choose_python(self, index: int) -> None:
        candidate = self._candidates[index]
        if candidate.info is None:
            message = (
                "Still checking this interpreter."
                if candidate.error is None
                else "This interpreter cannot run scripts."
            )
            self.notify(message, severity="warning")
            return
        self._python = candidate.python
        self._outputs = {}
        self._show("step-nodes")
        self._probe(candidate.python)

    # Step 3: nodes

    @textual.work(exclusive=True, group="probe")
    async def _probe(self, python: Path) -> None:
        assert self._script is not None

        status = self.query_one("#nodes-status", Static)
        loading = self.query_one("#probing", LoadingIndicator)
        self.query_one("#nodes", DataTable).clear()
        self.query_one("#nodes", DataTable).display = False
        self.query_one("#node-details", Static).display = False
        self.query_one("#nodes-next", Button).display = False
        loading.display = True

        status.update(Text(f"Loading {self._script.name} with {python}… (opening a source can take a while)"))

        try:
            outputs, _logs = await probe(python, self.kaze.worker, self._script, self._args)
        except WorkerError as error:
            status.update(Text(str(error), theme_color(self.app, "$error")))
            return
        except asyncio.CancelledError:
            status.update("")
            raise
        finally:
            loading.display = False
        self._show_outputs(outputs)

    def _show_outputs(self, outputs: dict[int, NodeInfo]) -> None:
        assert self._script is not None

        self._outputs = outputs
        self._default_choices()

        status = Text(f"{len(outputs)} output(s) in {self._script.name}")
        blocked = [str(index) for index in sorted(outputs) if node_problem(outputs[index])]
        if blocked:
            word = "output" if len(blocked) == 1 else "outputs"
            status.append(
                f" · {len(blocked)} cannot be encoded ({word} {', '.join(blocked)})",
                theme_color(self.app, "$error"),
            )

        self.query_one("#nodes-status", Static).update(status)
        table = self.query_one("#nodes", DataTable)
        table.clear()
        table.display = True

        self.query_one("#nodes-next", Button).display = True

        for index in sorted(outputs):
            table.add_row(*self._node_cells(index), key=str(index))

        self.refresh_bindings()
        table.focus()
        self._show_node_details()

    def _encoder_choices(self, kind: str) -> list[tuple[str, str]]:
        wants_video = kind == "video"
        choices = [
            (f"preset {name} ({preset.tool})", f"preset:{name}")
            for name, preset in sorted(self.kaze.presets.items())
            if preset.tool in self.kaze.adapters and self.kaze.adapters[preset.tool].is_video == wants_video
        ]
        choices += [
            (f"{tool} with recommended options", f"tool:{tool}")
            for tool, adapter in sorted(self.kaze.adapters.items())
            if adapter.is_video == wants_video
        ]
        return choices

    def _apply_encoder(self, choice: _NodeChoice, key: str) -> None:
        kind, _, name = key.partition(":")
        if kind == "preset":
            choice.encoder, choice.encoder_label = self.kaze.presets[name], f"preset {name}"
        else:
            choice.encoder, choice.encoder_label = self._tool_encoder(name), name

    def _tool_encoder(self, tool: str) -> EncoderSettings:
        adapter = self.kaze.adapters.get(tool)
        return EncoderSettings(tool, options=adapter.recommended_options() if adapter else {})

    def _encoder_label(self, encoder: EncoderSettings) -> str:
        for name, preset in sorted(self.kaze.presets.items()):
            if preset == encoder:
                return f"preset {name}"
        return encoder.tool if encoder == self._tool_encoder(encoder.tool) else f"{encoder.tool} (job settings)"

    def _default_choices(self) -> None:
        self._choices = {}
        first_video = min((i for i, n in self._outputs.items() if n["kind"] == "video"), default=None)
        for index, node in self._outputs.items():
            kind = node["kind"]
            choice = _NodeChoice(
                use=False, encoder=self._tool_encoder(_DEFAULT_TOOL[kind]), encoder_label=_DEFAULT_TOOL[kind]
            )
            presets = [key for _label, key in self._encoder_choices(kind) if key.startswith("preset:")]
            if presets:
                self._apply_encoder(choice, presets[0])
            if self._edit is None:
                choice.use = node["kind"] == "audio" or (index == first_video and not node_problem(node))
            self._choices[index] = choice
        if self._edit is None:
            return
        # Editing: start from the job's own tracks.
        for track in self._edit.spec.tracks:
            try:
                found = find_output(self._outputs, track.node, video=self.kaze.adapters[track.encoder.tool].is_video)
            except ValueError as error:
                self.notify(f"{error}. This track of the job is dropped.", severity="warning")
                continue

            self._choices[found["index"]] = _NodeChoice(
                use=True,
                encoder=track.encoder,
                encoder_label=self._encoder_label(track.encoder),
                meta=track.meta,
                track=track,
            )

    def _node_cells(self, index: int) -> tuple[str | Text, ...]:
        node, choice = self._outputs[index], self._choices[index]
        if node_problem(node):
            use, encoder, language = Text("blocked", theme_color(self.app, "$error")), "", ""
        else:
            use, encoder, language = Text("yes" if choice.use else "no"), choice.encoder_label, choice.meta.language
        return (use, str(index), node["kind"], Text(describe_node(node)), Text(encoder), language or "")

    def _selected_node(self) -> int | None:
        key = selected_row_key(self.query_one("#nodes", DataTable))
        return None if key is None else int(key)

    def _usable_node(self) -> int | None:
        """Return the selected output, or warn and return None when it cannot be encoded."""
        index = self._selected_node()
        if index is None:
            return None
        problem = node_problem(self._outputs[index])
        if problem:
            self.notify(f"Output {index} cannot be encoded: {problem}", severity="warning")
            return None
        return index

    def _show_node_details(self) -> None:
        panel = self.query_one("#node-details", Static)
        index = self._selected_node()
        panel.display = index is not None
        if index is None:
            return
        node = self._outputs[index]
        text = Text()
        problem = node_problem(node)
        if problem:
            text.append(f"Cannot be encoded: {problem}\n", theme_color(self.app, "$error"))
        text.append(describe_node(node))
        panel.border_title = f"Output {index} ({node['kind']})"
        panel.update(text)

    def _update_node_row(self, index: int) -> None:
        table = self.query_one("#nodes", DataTable)
        for column, value in zip(
            ("use", "node", "kind", "details", "encoder", "language"), self._node_cells(index), strict=True
        ):
            table.update_cell(str(index), column, value, update_width=True)

    def _submit_nodes(self) -> None:
        if not any(choice.use for choice in self._choices.values()):
            self.notify("Choose at least one output.", severity="error")
            return
        if not self._output_filled:
            self._fill_output_step()
        self._show("step-output")

    # Step 4: output
    def _fill_output_step(self) -> None:
        assert self._script is not None

        self._output_filled = True
        name, folder, mux_name, work = self._script.stem, str(self._script.parent), "", ""
        if self._edit is not None:
            spec = self._edit.spec
            name = spec.name
            track_folder = spec.tracks[0].output.parent if spec.tracks else None
            if spec.mux is not None:
                folder = str(spec.mux.output.parent)
                # Empty when the tracks are in the default folder, so they follow a new output folder.
                if track_folder is not None and track_folder != spec.mux.output.parent / RAW_FOLDER:
                    work = str(track_folder)
            elif track_folder is not None:
                folder = str(track_folder)
            self.query_one("#mux", Checkbox).value = spec.mux is not None

            if spec.mux is not None:
                self.query_one("#keep", Checkbox).value = spec.mux.keep_intermediates
                self.query_one("#mux-args", Input).value = join_args(spec.mux.extra_args, " ")
                self.query_one("#chapters", Input).value = str(spec.mux.chapters or "")
                self.query_one("#attachments", Input).value = join_args(map(str, spec.mux.attachments), " ")
                self._extras = list(spec.mux.extra_inputs)
                self._fill_extras(0)

                if spec.mux.output.name != f"{name}.mkv":
                    mux_name = spec.mux.output.name

        self.query_one("#name", Input).value = name
        self.query_one("#folder", Input).value = folder
        self.query_one("#mux-name", Input).value = mux_name
        self.query_one("#work-folder", Input).value = work
        self._output_defaults = (name, folder, mux_name, work)

    def _chapters(self) -> Path | None:
        """The chapter file of the form. Raises ValueError when it does not exist."""
        if not (text := unquote(self.query_one("#chapters", Input).value)):
            return None
        if not (path := Path(text).expanduser()).is_file():
            raise ValueError(f"Chapter file not found: {path}")
        return path.resolve()

    def _attachments(self) -> tuple[Path, ...]:
        """The attachment entries of the form. Raises ValueError when one finds no file."""
        try:
            args = split_args(self.query_one("#attachments", Input).value)
            entries = tuple(Path(arg).expanduser().resolve() for arg in args)
            mkvmerge.find_attachments(entries)
        except ValueError as error:
            raise ValueError(f"Attachments: {error}") from error
        return entries

    def _fill_extras(self, row: int) -> None:
        table = self.query_one("#extras", DataTable)
        table.clear()

        for index, extra in enumerate(self._extras):
            table.add_row(*_extra_cells(extra), key=str(index))

        if self._extras:
            table.move_cursor(row=min(row, len(self._extras) - 1))
        self.query_one("#extras-empty", Static).display = not self._extras
        self.refresh_bindings()

    def _edit_extra(self, index: int) -> None:
        def apply(extra: ExtraInput | None) -> None:
            if extra is not None:
                self._extras[index] = extra
                self._fill_extras(index)

        self.app.push_screen(ExtraInputDialog(f"Mux file {index + 1}", self._extras[index]), apply)

    def _checked_spec(self) -> JobSpec | None:
        """``build_spec``, or None after telling the user what is wrong."""
        try:
            return self.build_spec()
        except ValueError as error:
            self.notify(str(error), severity="error")
            return None

    @textual.work(exclusive=True)
    async def _add_job(self) -> None:
        spec = self._checked_spec()
        if spec is None:
            return

        queue = self.query_one("#queue", Select).value
        queue_name = queue if isinstance(queue, str) else "default"
        missing = missing_tools(spec, self.kaze.settings, self.kaze.adapters)
        if missing:
            question = (
                "These tools were not found:\n"
                + "\n".join(f"  {name}" for name in missing)
                + "\nThe job will fail until you install them or set their path in Settings. Continue?"
            )
            if not await self.app.push_screen_wait(ConfirmDialog(question, "Continue")):
                return

        outputs = [track.output for track in spec.tracks] + ([spec.mux.output] if spec.mux else [])
        existing = [path for path in outputs if path.exists()]
        if existing:
            names = "\n".join(f"  {path}" for path in existing)
            question = f"These files already exist and will be overwritten:\n{names}\nContinue?"
            if not await self.app.push_screen_wait(ConfirmDialog(question, "Continue")):
                return

        if self._edit is not None:
            try:
                await self.kaze.scheduler.replace_job(self._edit.id, spec, queue_name)
            except (ValueError, DaemonError) as error:
                self.notify(str(error), severity="error")
                return

            self.notify(f"Job {self._edit.id} ({spec.name}) saved. All its tasks will run again.")
        else:
            job_id = await self.kaze.call(self.kaze.scheduler.add_job(spec, queue_name))
            if job_id is None:
                return

            self.notify(f"Job {job_id} ({spec.name}) added.")

        queue_record = self.kaze.store.get_queue(queue_name)
        if queue_record is not None and queue_record.paused:
            self.notify(
                f"Queue '{queue_name}' is paused: the job will start when you resume it (Queues screen, p).",
                severity="warning",
                timeout=10,
            )

        if spec.python is not None:
            self.kaze.store.remember_interpreter(spec.script.parent, spec.python)

        self.kaze.action_show_jobs()

    @textual.work(exclusive=True)
    async def _save_job_file(self) -> None:
        spec = self._checked_spec()
        if spec is not None:
            await save_job_file_dialog(self.app, spec)


def _extra_cells(extra: ExtraInput) -> tuple[str | Text, ...]:
    flags: list[str] = []
    for word, flag in (("default", extra.meta.default), ("forced", extra.meta.forced)):
        if flag is not None:
            flags.append(word if flag else f"not {word}")
    return (
        Text(extra.path.name),
        str(extra.track),
        extra.meta.language or "",
        Text(extra.meta.name or ""),
        ", ".join(flags),
        Text(join_args(extra.args, " ")),
    )

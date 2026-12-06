"""
The ``/batch`` screen: add the jobs of a job template of the project.
It shows the jobs before they are added, so the user can skip a wrong one, like a script found by mistake.
"""

from typing import ClassVar, override

import textual
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.widgets import Button, Footer, Header, Input, Label, Select, SelectionList, Static
from textual.widgets.selection_list import Selection

from ...config import ConfigError, ProjectConfig
from ...jobtemplate import expand, parse_assignments, template_queue
from ...model import JobSpec
from ...tools import missing_tools
from ..base import KazeScreen
from ..dialogs import ConfirmDialog


class BatchScreen(KazeScreen):
    CSS_PATH = "batch.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "back", "Back")]

    def __init__(self, project: ProjectConfig) -> None:
        super().__init__()
        self._project = project
        self._specs: list[JobSpec] = []

    @override
    def compose(self) -> ComposeResult:
        names = sorted(self._project.jobs)
        yield Header()
        yield Static(Text(f"Add jobs from a template  ·  project: {self._project.path}"), classes="title")
        with VerticalScroll(classes="form"):
            yield Label("Template")
            yield Select([(name, name) for name in names], value=names[0], allow_blank=False, id="template")
            yield Label("Values: key=values separated by spaces, like ep=01..12 ver=v2")
            yield Input(placeholder="Empty: find the values from the files that match the script", id="values")
            yield Label("Queue")
            yield Input(id="queue")
            yield Static(id="batch-error")
            yield Label("Jobs  ·  Space = add/skip  ·  Enter in a field = add the jobs")
            yield SelectionList[int](id="batch-jobs")
            yield Button("Add jobs", variant="primary", id="add")
        yield Footer()

    def on_mount(self) -> None:
        self._template_changed()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "template":
            self._template_changed()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "values":
            self._show_jobs()

    def on_input_submitted(self, _event: Input.Submitted) -> None:
        self._add_jobs()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "add":
            self._add_jobs()

    def _template_name(self) -> str:
        return str(self.query_one("#template", Select).value)

    def _template_changed(self) -> None:
        template = self._project.jobs[self._template_name()]
        try:
            queue = template_queue(template) or "default"
        except ConfigError as error:
            self.notify(str(error), severity="error", timeout=10)
            queue = "default"

        self.query_one("#queue", Input).value = queue
        self._show_jobs()

    def _show_jobs(self) -> None:
        """Expand the template again, and select every job."""
        error = self.query_one("#batch-error", Static)
        jobs = self.query_one("#batch-jobs", SelectionList)
        try:
            items = self.query_one("#values", Input).value.split()
            self._specs = expand(
                self._project,
                self._template_name(),
                parse_assignments(items),
                self.kaze.global_presets,
                self.kaze.adapters,
            )
            error.update("")
        except ConfigError as problem:
            self._specs = []
            error.update(Text(str(problem)))
        jobs.clear_options()
        jobs.add_options([Selection(_label(spec), index, initial_state=True) for index, spec in enumerate(self._specs)])

    @textual.work(exclusive=True)
    async def _add_jobs(self) -> None:
        jobs: SelectionList[int] = self.query_one("#batch-jobs", SelectionList)
        specs = [self._specs[index] for index in sorted(jobs.selected)]
        if not specs:
            self.notify("No job to add.", severity="warning")
            return

        missing = sorted({
            name for spec in specs for name in missing_tools(spec, self.kaze.settings, self.kaze.adapters)
        })
        if missing:
            question = (
                "These tools were not found:\n"
                + "\n".join(f"  {name}" for name in missing)
                + "\nThe jobs will fail until you install them or set their path in Settings. Continue?"
            )
            if not await self.app.push_screen_wait(ConfirmDialog(question, "Continue")):
                return

        queue = self.query_one("#queue", Input).value.strip() or "default"
        added = 0
        for spec in specs:
            if await self.kaze.call(self.kaze.scheduler.add_job(spec, queue)) is None:
                break
            added += 1
        if added:
            self.notify(f"{added} job(s) added to queue {queue}.")
            self.kaze.action_show_jobs()


def _label(spec: JobSpec) -> Text:
    output = spec.mux.output if spec.mux is not None else spec.tracks[0].output
    return Text(f"{spec.name}  ·  {spec.script.name} → {output.name}")

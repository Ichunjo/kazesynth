from collections import Counter
from typing import ClassVar, override

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.widgets import DataTable, Footer, Header, Static

from ...core.events import TaskOutput
from ...core.model import OnDone, OnFailure, QueueRecord, State
from ..base import KazeScreen, SchedulerUpdate, progress_bar, selected_row_key
from ..dialogs import ConfirmDialog, PromptDialog

BAR_WIDTH = 12
CONCURRENCY_GROUP = Binding.Group(description="Parallel")


class QueuesScreen(KazeScreen):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back", show=False),
        Binding("n", "new_queue", "New queue"),
        Binding("p", "set_paused(True)", "Pause"),
        Binding("p", "set_paused(False)", "Resume"),
        Binding("plus", "concurrency(1)", "Parallel +", group=CONCURRENCY_GROUP),
        Binding("minus", "concurrency(-1)", "Parallel -", group=CONCURRENCY_GROUP),
        Binding("f", "toggle_failure", "On failure"),
        Binding("d", "toggle_done", "On done"),
        Binding("x", "delete_queue", "Delete"),
    ]

    @override
    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Queues", classes="title")
        yield DataTable(id="queues", cursor_type="row", zebra_stripes=True)
        yield Footer(compact=True)

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "set_paused":
            queue = self._selected_queue()
            return (queue is not None and queue.paused) != parameters[0]
        return True

    def on_mount(self) -> None:
        table = self.query_one("#queues", DataTable)
        for label, key in (("Queue", "name"), ("State", "state"), ("Parallel jobs", "concurrency")):
            table.add_column(label, key=key)
        for label, key in (("On failure", "on_failure"), ("On done", "on_done"), ("Pending", "pending")):
            table.add_column(label, key=key)
        table.add_column("Running", key="running")
        table.add_column("Progress", key="progress")
        self._ensure_queue("default")
        self.refresh_view()

    def on_screen_resume(self) -> None:
        self.refresh_view()

    def on_scheduler_update(self, message: SchedulerUpdate) -> None:
        if not isinstance(message.event, TaskOutput):  # progress does not change the counts
            self.refresh_view()

    def refresh_view(self) -> None:
        table = self.query_one("#queues", DataTable)
        selected = self._selected()
        jobs = self.kaze.store.list_jobs()
        counts = Counter((job.queue, job.state) for job in jobs)
        totals = Counter(job.queue for job in jobs)
        table.clear()
        for queue in self.kaze.store.list_queues():
            table.add_row(
                Text(queue.name),
                "paused" if queue.paused else "running",
                str(queue.concurrency),
                str(queue.on_failure),
                str(queue.on_done),
                str(counts[queue.name, State.PENDING]),
                str(counts[queue.name, State.RUNNING]),
                self._progress_cell(
                    totals[queue.name], counts[queue.name, State.PENDING] + counts[queue.name, State.RUNNING]
                ),
                key=queue.name,
            )
        if selected is not None and selected in table.rows:
            table.move_cursor(row=table.get_row_index(selected))
        self.refresh_bindings()

    def on_data_table_row_highlighted(self) -> None:
        self.refresh_bindings()

    async def action_set_paused(self, paused: bool) -> None:
        queue = self._selected_queue()
        if queue is not None:
            await self.kaze.call(self.kaze.scheduler.set_queue_paused(queue.name, paused=paused))

    async def action_concurrency(self, step: int) -> None:
        queue = self._selected_queue()
        if queue is not None and queue.concurrency + step >= 1:
            await self.kaze.call(self.kaze.scheduler.update_queue(queue.name, concurrency=queue.concurrency + step))

    async def action_toggle_failure(self) -> None:
        queue = self._selected_queue()
        if queue is not None:
            other = OnFailure.CONTINUE if queue.on_failure is OnFailure.STOP else OnFailure.STOP
            await self.kaze.call(self.kaze.scheduler.update_queue(queue.name, on_failure=other))

    async def action_toggle_done(self) -> None:
        queue = self._selected_queue()
        if queue is not None:
            other = OnDone.RUNNING if queue.on_done is OnDone.PAUSED else OnDone.PAUSED
            await self.kaze.call(self.kaze.scheduler.update_queue(queue.name, on_done=other))

    def action_new_queue(self) -> None:
        def create(name: str | None) -> None:
            if name and name.strip():
                self._ensure_queue(name.strip())
                self.refresh_view()

        self.app.push_screen(PromptDialog("Name of the new queue"), create)

    def action_delete_queue(self) -> None:
        name = self._selected()
        if name is None:
            return

        def delete(confirmed: bool | None) -> None:
            if confirmed:
                try:
                    self.kaze.store.delete_queue(name)
                except ValueError as error:
                    self.notify(str(error), severity="warning")
                self.refresh_view()

        self.app.push_screen(ConfirmDialog(f"Delete queue {name!r}? It must have no jobs.", "Delete"), delete)

    def _ensure_queue(self, name: str) -> None:
        settings = self.kaze.settings
        self.kaze.store.ensure_queue(name, on_failure=settings.on_failure, on_done=settings.on_done)

    def _progress_cell(self, total: int, left: int) -> Text:
        if total == 0:
            return Text("")

        finished = total - left
        return progress_bar(self.app, finished / total, BAR_WIDTH) + Text(f" {finished}/{total}")

    def _selected(self) -> str | None:
        return selected_row_key(self.query_one("#queues", DataTable))

    def _selected_queue(self) -> QueueRecord | None:
        name = self._selected()
        return self.kaze.store.get_queue(name) if name else None

from collections.abc import Iterable, Sequence
from typing import ClassVar, override

import textual
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Footer, Header, ProgressBar, Static, TextArea

from ...live import LOADING_SCRIPT
from ...model import JobRecord, State
from ...patching import parse_ranges
from ...runner import LogLine, MuxProgress, Progress
from ...scheduler import JobChanged, JobPaused, TaskChanged, TaskOutput
from ..base import KazeScreen, SchedulerUpdate, progress_bar, selected_row_key, theme_color
from ..dialogs import ConfirmDialog, PromptDialog, save_job_file_dialog
from .new_job import NewJobScreen

LOG_TAIL = 1000
LIST_BAR_WIDTH = 12
EXTERNAL_REFRESH = 3.0
MOVE_GROUP = Binding.Group(description="Move")


class TaskLog(TextArea):
    def __init__(self, *, max_lines: int, id: str | None = None) -> None:
        # Without a cursor, the arrow keys scroll, and adding text never moves the view.
        super().__init__(read_only=True, show_cursor=False, highlight_cursor_line=False, id=id)
        self.max_lines = max_lines

    def show_lines(self, lines: Sequence[str]) -> None:
        self.load_text("".join(f"{line}\n" for line in lines[-self.max_lines :]))
        self.scroll_end(animate=False)

    def add_lines(self, lines: Iterable[str]) -> None:
        follow = self.is_vertical_scroll_end
        self.insert("".join(f"{line}\n" for line in lines), self.document.end)
        # Each line ends with a newline, so the last row is empty and does not count.
        extra = self.document.line_count - 1 - self.max_lines
        if extra > 0:
            self.delete((0, 0), (extra, 0))
        # ctrl+z undoes edits even in read-only mode. With no history, it does nothing.
        self.history.clear()
        if follow:
            self.scroll_end(animate=False, immediate=True, x_axis=False)


class _JobActions(KazeScreen):
    def selected_job_id(self) -> int | None:
        raise NotImplementedError

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in {"pause_job", "resume_job"}:
            job_id = self.selected_job_id()
            paused = job_id is not None and self.kaze.scheduler.is_paused(job_id)
            return paused == (action == "resume_job")
        return True

    async def action_cancel_job(self) -> None:
        job_id = self.selected_job_id()
        if job_id is not None:
            await self.kaze.call(self.kaze.scheduler.cancel_job(job_id))

    async def action_pause_job(self) -> None:
        job_id = self.selected_job_id()
        if job_id is not None and self.kaze.scheduler.is_active(job_id):
            await self.kaze.call(self.kaze.scheduler.pause_job(job_id))
            self.refresh_view()

    async def action_resume_job(self) -> None:
        job_id = self.selected_job_id()
        if job_id is not None:
            await self.kaze.call(self.kaze.scheduler.resume_job(job_id))
            self.refresh_view()

    async def action_retry_job(self) -> None:
        job_id = self.selected_job_id()
        if job_id is not None:
            await self.kaze.call(self.kaze.scheduler.retry_job(job_id))

    async def action_continue_job(self) -> None:
        job_id = self.selected_job_id()
        if job_id is not None:
            await self.kaze.call(self.kaze.scheduler.continue_job(job_id))

    @textual.work(exclusive=True)
    async def action_patch_job(self) -> None:
        job_id = self.selected_job_id()
        if job_id is None:
            return

        prompt = PromptDialog(f"Frames of job {job_id} to encode again", placeholder="1200-1450 30000-30200")
        if not (text := await self.app.push_screen_wait(prompt)):
            return

        try:
            ranges = parse_ranges(text)
        except ValueError as error:
            self.notify(str(error), severity="warning")
            return

        await self.kaze.call(self.kaze.scheduler.patch_job(job_id, ranges))

    def refresh_view(self) -> None:
        raise NotImplementedError

    def state_text(self, job: JobRecord) -> str:
        if self.kaze.scheduler.is_paused(job.id):
            return "paused"
        if job.state == State.PENDING:
            queue = self.kaze.store.get_queue(job.queue)
            if queue is not None and queue.paused:
                return "pending (queue paused)"
        return str(job.state)


class JobsScreen(_JobActions):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back", show=False),
        Binding("n", "app.new_job", "New"),
        Binding("p", "pause_job", "Pause"),
        Binding("p", "resume_job", "Resume"),
        Binding("c", "cancel_job", "Cancel"),
        Binding("r", "retry_job", "Retry"),
        Binding("R", "continue_job", "Continue", show=False),
        Binding("P", "patch_job", "Patch", show=False),
        Binding("e", "edit_job", "Edit"),
        Binding("s", "save_job_file", "Save"),
        Binding("x", "remove_job", "Remove"),
        Binding("X", "remove_done_jobs", "Remove done", show=False),
        Binding("shift+up", "move_job(-1)", "Move up", key_display="⇧↑", group=MOVE_GROUP),
        Binding("shift+down", "move_job(1)", "Move down", key_display="⇧↓", group=MOVE_GROUP),
    ]

    @override
    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Jobs  ·  Enter: details", classes="title")
        yield DataTable(id="jobs", cursor_type="row", zebra_stripes=True)
        yield Footer(compact=True)

    def on_mount(self) -> None:
        table = self.query_one("#jobs", DataTable)
        for label, key in (("ID", "id"), ("Queue", "queue"), ("Name", "name"), ("State", "state"), ("Task", "task")):
            table.add_column(label, key=key)
        table.add_column("Progress", key="progress")
        self.refresh_view()
        # Jobs can change outside this window (`kaze add`, `retry`, ...).
        self._signature = self._store_signature()
        self.set_interval(EXTERNAL_REFRESH, self._refresh_if_changed)

    def on_screen_resume(self) -> None:
        self.refresh_view()

    @override
    def selected_job_id(self) -> int | None:
        key = selected_row_key(self.query_one("#jobs", DataTable))
        return None if key is None else int(key)

    @override
    def refresh_view(self) -> None:
        table = self.query_one("#jobs", DataTable)
        selected = self.selected_job_id()
        table.clear()
        for job in self.kaze.store.list_jobs():
            table.add_row(
                str(job.id),
                Text(job.queue),
                Text(job.spec.name),
                self.state_text(job),
                self._task_text(job),
                self._progress_cell(job.id, job.reason),
                key=str(job.id),
            )
        if selected is not None and str(selected) in table.rows:
            table.move_cursor(row=table.get_row_index(str(selected)))
        self.refresh_bindings()

    def on_data_table_row_highlighted(self) -> None:
        self.refresh_bindings()

    def on_scheduler_update(self, message: SchedulerUpdate) -> None:
        event = message.event
        if isinstance(event, TaskOutput):
            if isinstance(event.event, Progress | MuxProgress):
                table = self.query_one("#jobs", DataTable)
                if str(event.job_id) in table.rows:
                    table.update_cell(str(event.job_id), "progress", self._progress_cell(event.job_id))
            return
        self.refresh_view()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key.value is not None:
            self.app.push_screen(JobDetailScreen(int(event.row_key.value)))

    def action_edit_job(self) -> None:
        job_id = self.selected_job_id()
        job = self.kaze.store.get_job(job_id) if job_id is not None else None
        if job is None:
            return
        if self.kaze.scheduler.is_active(job.id):
            self.notify("Cancel the job before editing it.", severity="warning")
            return
        self.app.push_screen(NewJobScreen(edit=job))

    @textual.work(exclusive=True)
    async def action_save_job_file(self) -> None:
        job_id = self.selected_job_id()
        job = self.kaze.store.get_job(job_id) if job_id is not None else None
        if job is not None:
            await save_job_file_dialog(self.app, job.spec)

    def action_move_job(self, offset: int) -> None:
        job_id = self.selected_job_id()
        if job_id is not None and self.kaze.store.move_job(job_id, offset):
            self.refresh_view()

    def action_remove_job(self) -> None:
        job_id = self.selected_job_id()
        if job_id is None:
            return
        if self.kaze.scheduler.is_active(job_id):
            self.notify("Cancel the job before removing it.", severity="warning")
            return

        async def remove(confirmed: bool | None) -> None:
            if confirmed:
                await self.kaze.call(self.kaze.scheduler.remove_job(job_id))
                self.refresh_view()

        self.app.push_screen(
            ConfirmDialog(f"Remove job {job_id} and its logs? Encoded files are kept.", "Remove"), remove
        )

    def action_remove_done_jobs(self) -> None:
        if not (job_ids := [job.id for job in self.kaze.store.list_jobs() if job.state == State.DONE]):
            self.notify("No job is done.")
            return

        async def remove_all() -> None:
            for job_id in job_ids:
                # A job retried or patched since the question is no longer done, so it stays.
                job = self.kaze.store.get_job(job_id)
                if job is not None and job.state == State.DONE:
                    await self.kaze.scheduler.remove_job(job_id)

        async def remove(confirmed: bool | None) -> None:
            if confirmed:
                await self.kaze.call(remove_all())  # stops at the first error, so it shows only once
                self.refresh_view()

        jobs = "the done job and its logs" if len(job_ids) == 1 else f"the {len(job_ids)} done jobs and their logs"
        self.app.push_screen(ConfirmDialog(f"Remove {jobs}? Encoded files are kept.", "Remove"), remove)

    def _store_signature(self) -> tuple[tuple[int, str, str], ...]:
        return tuple((job.id, job.queue, str(job.state)) for job in self.kaze.store.list_jobs())

    def _refresh_if_changed(self) -> None:
        signature = self._store_signature()
        if signature != self._signature:
            self._signature = signature
            self.refresh_view()

    def _task_text(self, job: JobRecord) -> str:
        tasks = self.kaze.store.tasks(job.id)
        live = self.kaze.live.get(job.id)
        if live is not None and live.index < len(tasks):
            return f"{live.index + 1}/{len(tasks)} {tasks[live.index].kind}"
        done = sum(1 for task in tasks if task.state == State.DONE)
        return f"{done}/{len(tasks)} done"

    def _progress_cell(self, job_id: int, reason: str | None = None) -> Text:
        if (live := self.kaze.live.get(job_id)) is not None:
            paused = self.kaze.scheduler.is_paused(job_id)
            return progress_bar(self.app, live.percent / 100, LIST_BAR_WIDTH) + Text(f" {live.text(paused=paused)}")
        return Text(LOADING_SCRIPT) if self.kaze.live.is_loading(job_id) else Text(_first_line(reason, 60))


class JobDetailScreen(_JobActions):
    CSS_PATH = "jobs.tcss"

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back", show=False),
        Binding("c", "cancel_job", "Cancel"),
        Binding("p", "pause_job", "Pause"),
        Binding("p", "resume_job", "Resume"),
        Binding("r", "retry_job", "Retry"),
        Binding("R", "continue_job", "Continue"),
        Binding("P", "patch_job", "Patch"),
    ]

    def __init__(self, job_id: int) -> None:
        super().__init__()
        self.job_id = job_id
        self._log_task: int | None = None

    @override
    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="detail"):
            yield Static(id="info")
            yield DataTable(id="tasks", cursor_type="row", zebra_stripes=True)
            with Horizontal(id="progress"):
                yield Static(id="progress-task")
                yield ProgressBar(total=100, show_percentage=False, show_eta=False, id="progress-bar")
                yield Static(id="progress-text")
            yield TaskLog(max_lines=LOG_TAIL, id="log")
        yield Footer(compact=True)

    def on_mount(self) -> None:
        table = self.query_one("#tasks", DataTable)
        for label, key in (("#", "index"), ("Kind", "kind"), ("Task", "label"), ("State", "state")):
            table.add_column(label, key=key)
        table.add_column("Reason", key="reason")
        self.refresh_view()
        live = self.kaze.live.get(self.job_id)
        if live is not None and live.index < table.row_count:
            table.move_cursor(row=live.index)
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        if row_key.value is not None:
            self._log_task = None
            self._show_log(int(row_key.value))

    @override
    def selected_job_id(self) -> int | None:
        return self.job_id

    @override
    def refresh_view(self) -> None:
        job = self.kaze.store.get_job(self.job_id)
        if job is None:
            self.app.pop_screen()
            return
        spec = job.spec
        info = Text.assemble(
            (spec.name, "bold"),
            f"  ·  job {job.id}  ·  queue {job.queue}  ·  {self.state_text(job)}\n",
            f"Script: {spec.script}\n",
            f"Python: {spec.python or 'detected when the job starts'}",
        )
        if job.reason:
            info.append("\n" + job.reason.strip(), style=theme_color(self.app, "$error"))
        self.query_one("#info", Static).update(info)

        table = self.query_one("#tasks", DataTable)
        cursor = table.cursor_row
        table.clear()
        for task in self.kaze.store.tasks(self.job_id):
            table.add_row(
                str(task.index),
                str(task.kind),
                Text(task.label),
                str(task.state),
                Text(_first_line(task.reason)),
                key=str(task.index),
            )
        if 0 <= cursor < table.row_count:
            table.move_cursor(row=cursor)
        self._update_progress()
        self.refresh_bindings()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key.value is not None:
            self._show_log(int(event.row_key.value))

    def on_scheduler_update(self, message: SchedulerUpdate) -> None:
        event = message.event
        match event:
            case TaskOutput(job_id=self.job_id, index=index, event=LogLine(source=source, text=text)):
                if index == self._log_task:
                    self.query_one("#log", TaskLog).add_lines([f"[{source}] {text}"])
            case TaskOutput(job_id=self.job_id):
                self._update_progress()
            case JobChanged(job_id=self.job_id) | TaskChanged(job_id=self.job_id) | JobPaused(job_id=self.job_id):
                self.refresh_view()
            case _:
                pass

    def _update_progress(self) -> None:
        live = self.kaze.live.get(self.job_id)
        loading = self.kaze.live.is_loading(self.job_id)
        self.query_one("#progress", Horizontal).display = live is not None or loading

        task = self.query_one("#progress-task", Static)
        bar = self.query_one("#progress-bar", ProgressBar)
        text = self.query_one("#progress-text", Static)

        if live is not None:
            task.update(Text(f"Task {live.index}"))
            # Without a total, the bar moves back and forth: Kazé waits for the first progress.
            bar.update(total=100 if live.started else None, progress=live.percent)
            text.update(Text(live.text(paused=self.kaze.scheduler.is_paused(self.job_id))))
        elif loading:
            task.update(Text())
            bar.update(total=None)
            text.update(Text(LOADING_SCRIPT))

    def _show_log(self, index: int) -> None:
        if index == self._log_task:
            return
        self._log_task = index
        log = self.query_one("#log", TaskLog)
        path = self.kaze.paths.task_log(self.job_id, index)
        if path.is_file():
            log.show_lines(path.read_text(encoding="utf-8", errors="replace").splitlines())
            return
        lines = ["No log yet."]
        job = self.kaze.store.get_job(self.job_id)
        if job is not None:
            if job.reason:
                lines += job.reason.strip().splitlines()
            elif job.state == State.PENDING:
                queue = self.kaze.store.get_queue(job.queue)
                if queue is not None and queue.paused:
                    lines.append(f"Queue '{queue.name}' is paused; the job starts when it resumes (Queues: p).")
        log.show_lines(lines)


def _first_line(text: str | None, width: int = 80) -> str:
    if not text:
        return ""
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line if len(line) <= width else line[: width - 1] + "…"

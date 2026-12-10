"""The queues, jobs and job detail screens, and the task log."""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from pathlib import Path
from typing import override

import pytest
from textual.app import App, ComposeResult
from textual.widgets import DataTable, Input, ProgressBar, Static

from kazesynth.config import Settings
from kazesynth.jobfile import load_job_file
from kazesynth.model import EncoderSettings, FrameRange, JobSpec, OnDone, OnFailure, State, TaskKind, TrackSpec
from kazesynth.paths import Paths
from kazesynth.runner import Progress
from kazesynth.scheduler import JobChanged, JobPaused, TaskChanged, TaskOutput
from kazesynth.ui.dialogs import ConfirmDialog, PromptDialog
from kazesynth.ui.screens.jobs import JobDetailScreen, JobsScreen, TaskLog
from kazesynth.ui.screens.queues import QueuesScreen

from ..helpers import FAKES, LONG, PATTERNS
from .helpers import SIZE, connected, footer_keys, make_app, notifications, wait_for


async def test_delete_queue(paths: Paths, tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_app(paths, worker)
    app.store.ensure_queue("empty", on_failure=OnFailure.STOP)
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)  # the job must stay pending
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )
    app.store.add_job("night", spec, [])
    warnings = notifications(app, monkeypatch)

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_queues()
        await wait_for(pilot, lambda: isinstance(app.screen, QueuesScreen) and bool(app.screen.query("#queues")))
        table = app.screen.query_one("#queues", DataTable)
        await wait_for(pilot, lambda: table.row_count == 3)

        # An empty queue is deleted after the confirm.
        table.move_cursor(row=table.get_row_index("empty"))
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog))
        await pilot.click("#ok")
        await wait_for(pilot, lambda: table.row_count == 2)
        assert app.store.get_queue("empty") is None

        # A queue with a job stays.
        table.move_cursor(row=table.get_row_index("night"))
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog))
        await pilot.click("#ok")
        await wait_for(pilot, lambda: any("still has jobs" in warning for warning in warnings))
        assert table.row_count == 2
        assert app.store.get_queue("night") is not None


async def test_queue_pause_key_follows_the_selected_queue(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)

    def night_paused() -> bool:
        queue = app.store.get_queue("night")
        return queue is not None and queue.paused

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_queues()
        await wait_for(pilot, lambda: isinstance(app.screen, QueuesScreen) and bool(app.screen.query("#queues")))
        table = app.screen.query_one("#queues", DataTable)
        await wait_for(pilot, lambda: table.row_count == 2)

        # One `p` key that says what it does, and the parallel keys as one group.
        table.move_cursor(row=table.get_row_index("night"))
        others = ["+", "-", "Parallel", "f On failure", "d On done", "x Delete", "? Keys"]
        await wait_for(pilot, lambda: footer_keys(app) == ["n New queue", "p Resume", *others])
        table.move_cursor(row=table.get_row_index("default"))
        await wait_for(pilot, lambda: footer_keys(app) == ["n New queue", "p Pause", *others])
        table.move_cursor(row=table.get_row_index("night"))
        await wait_for(pilot, lambda: "p Resume" in footer_keys(app))

        await pilot.press("p")
        await wait_for(pilot, lambda: not night_paused() and "p Pause" in footer_keys(app))
        await pilot.press("p")
        await wait_for(pilot, lambda: night_paused() and "p Resume" in footer_keys(app))


async def test_queue_on_done_key_switches_the_value(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    def on_done() -> OnDone | None:
        queue = app.store.get_queue("default")
        return None if queue is None else queue.on_done

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        app.action_show_queues()
        await wait_for(pilot, lambda: isinstance(app.screen, QueuesScreen) and bool(app.screen.query("#queues")))
        table = app.screen.query_one("#queues", DataTable)
        await wait_for(pilot, lambda: table.row_count == 1)
        assert str(table.get_cell("default", "on_done")) == "running"

        await pilot.press("d")
        await wait_for(
            pilot, lambda: on_done() is OnDone.PAUSED and str(table.get_cell("default", "on_done")) == "paused"
        )
        await pilot.press("d")
        await wait_for(pilot, lambda: on_done() is OnDone.RUNNING)


async def test_queues_and_jobs_show_progress_bars(paths: Paths, tmp_path: Path, worker: Path) -> None:
    app = make_app(paths, worker)
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)  # the jobs must stay pending
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )
    tasks = [(TaskKind.VIDEO, "video")]
    app.store.set_job_state(app.store.add_job("night", spec, tasks), State.DONE)
    encoding = app.store.add_job("night", spec, tasks)
    app.store.add_job("night", spec, tasks)

    async with app.run_test(size=SIZE) as pilot:
        # Queues: finished jobs out of all jobs. An empty queue shows no bar.
        app.action_show_queues()
        await wait_for(pilot, lambda: isinstance(app.screen, QueuesScreen) and bool(app.screen.query("#queues")))
        queues = app.screen.query_one("#queues", DataTable)
        await wait_for(pilot, lambda: queues.row_count == 2)
        assert str(queues.get_cell("night", "progress")) == "━" * 4 + "─" * 8 + " 1/3"
        assert str(queues.get_cell("default", "progress")) == ""

        # Jobs: the bar of the running task follows the progress events.
        app.action_show_jobs()
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen) and bool(app.screen.query("#jobs")))
        jobs = app.screen.query_one("#jobs", DataTable)
        # The footer is one row: rare keys are hidden (`?` lists them), and the move keys are one group.
        expected_keys = ["n New", "p Pause", "c Cancel", "r Retry", "e Edit", "s Save", "x Remove", "⇧↑", "⇧↓", "Move"]
        await wait_for(pilot, lambda: footer_keys(app) == [*expected_keys, "? Keys"])
        # Before the first progress, the job probes its script, then its task starts.
        app._on_scheduler_event(JobChanged(encoding, State.RUNNING))
        await wait_for(pilot, lambda: str(jobs.get_cell(str(encoding), "progress")) == "loading script…")
        app._on_scheduler_event(TaskChanged(encoding, 0, State.RUNNING))
        await wait_for(pilot, lambda: str(jobs.get_cell(str(encoding), "progress")) == "─" * 12 + " starting…")
        app._on_scheduler_event(TaskOutput(encoding, 0, Progress(frame=50, total=100, fps=10.0, encoder=None)))
        expected = "━" * 6 + "─" * 6 + "  50.0% · 50/100 · 10.00 fps · eta 0:00:05"
        await wait_for(pilot, lambda: str(jobs.get_cell(str(encoding), "progress")) == expected)

        # Job detail: a ProgressBar widget that fills the space between the two labels.
        app.push_screen(JobDetailScreen(encoding))
        await wait_for(pilot, lambda: isinstance(app.screen, JobDetailScreen) and bool(app.screen.query("#progress")))
        detail = app.screen
        bar = detail.query_one("#progress-bar", ProgressBar)
        text = detail.query_one("#progress-text", Static)
        await wait_for(
            pilot,
            lambda: (
                (bar.percentage is not None and math.isclose(bar.percentage, 0.5))
                and str(text.render()) == " 50.0% · 50/100 · 10.00 fps · eta 0:00:05"
            ),
        )
        assert str(detail.query_one("#progress-task", Static).render()) == "Task 0"
        assert bar.size.width > SIZE[0] // 2

        # A pause from another client: the detail view says so and drops the stale speed.
        # ``_apply`` is where an event from the process that runs jobs enters the client.
        # The `p` key says what it does: Pause or Resume.
        info = detail.query_one("#info", Static)
        await wait_for(pilot, lambda: "p Pause" in footer_keys(app))
        app.scheduler._apply(JobPaused(encoding, paused=True))
        await wait_for(pilot, lambda: "·  paused\n" in str(info.render()) and str(text.render()) == " 50.0% · 50/100")
        await wait_for(pilot, lambda: "p Resume" in footer_keys(app) and "p Pause" not in footer_keys(app))
        app.scheduler._apply(JobPaused(encoding, paused=False))
        await wait_for(pilot, lambda: str(text.render()) == " 50.0% · 50/100 · 10.00 fps · eta 0:00:05")
        await wait_for(pilot, lambda: "p Pause" in footer_keys(app))
        assert "·  paused\n" not in str(info.render())

        # Without a running job, the progress line is hidden.
        app._on_scheduler_event(JobChanged(encoding, State.DONE))
        await wait_for(pilot, lambda: not detail.query_one("#progress").display)

        # Before the first progress, the bar moves back and forth: it has no total.
        app._on_scheduler_event(JobChanged(encoding, State.RUNNING))
        await wait_for(pilot, lambda: detail.query_one("#progress").display)
        await wait_for(pilot, lambda: bar.total is None and str(text.render()) == "loading script…")
        app._on_scheduler_event(TaskChanged(encoding, 0, State.RUNNING))
        await wait_for(pilot, lambda: bar.total is None and str(text.render()) == "starting…")
        assert str(detail.query_one("#progress-task", Static).render()) == "Task 0"
        app._on_scheduler_event(TaskOutput(encoding, 0, Progress(frame=50, total=100, fps=10.0, encoder=None)))
        await wait_for(pilot, lambda: bar.total == 100 and bar.percentage is not None)


async def test_cancel_during_probe(paths: Paths, tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(paths, worker)
    spec = JobSpec(
        name="slow",
        script=LONG,
        python=vs_python,
        script_args={"sleep": "30"},
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        job_id = await app.scheduler.add_job(spec)
        await wait_for(pilot, lambda: app.scheduler.is_active(job_id))
        await pilot.pause(1.0)  # validation done, now probing (the script sleeps)
        started = time.monotonic()
        await app.scheduler.cancel_job(job_id)
        await wait_for(pilot, lambda: not app.scheduler.is_active(job_id), seconds=10)
        assert time.monotonic() - started < 10
        job = app.store.get_job(job_id)
        assert job is not None
        assert job.state == State.CANCELLED


async def test_continue_a_cancelled_job(paths: Paths, tmp_path: Path, worker: Path) -> None:
    app = make_app(paths, worker)
    app.store.ensure_queue("hold", on_failure=OnFailure.STOP)
    app.store.update_queue("hold", paused=True)  # the job must stay pending
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.264"),),
    )
    job_id = app.store.add_job("hold", spec, [(TaskKind.VIDEO, "video")])
    app.store.set_task_state(job_id, 0, State.CANCELLED, "Stopped by the user")
    app.store.set_job_state(job_id, State.CANCELLED)

    def job_state() -> State | None:
        job = app.store.get_job(job_id)
        return None if job is None else job.state

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        app.action_show_jobs()
        await wait_for(pilot, lambda: bool(app.screen.query("#jobs")))
        await pilot.press("R")
        await wait_for(pilot, lambda: job_state() == State.PENDING)
    assert app.store.tasks(job_id)[0].state == State.CANCELLED, "the stopped video task waits to continue"


async def test_remove_done_jobs(paths: Paths, tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_app(paths, worker)
    app.store.ensure_queue("hold", on_failure=OnFailure.STOP)
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.264"),),
    )
    job_ids = [app.store.add_job("hold", spec, [(TaskKind.VIDEO, "video")]) for _ in range(3)]
    for job_id, state in zip(job_ids, (State.DONE, State.CANCELLED, State.DONE), strict=True):
        app.store.set_task_state(job_id, 0, state)
        app.store.set_job_state(job_id, state)
    messages = notifications(app, monkeypatch)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        app.action_show_jobs()
        await wait_for(pilot, lambda: bool(app.screen.query("#jobs")))
        table = app.screen.query_one("#jobs", DataTable)
        await wait_for(pilot, lambda: table.row_count == 3)

        await pilot.press("X")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog) and bool(app.screen.query(".dialog-text")))
        assert "the 2 done jobs" in str(app.screen.query_one(".dialog-text", Static).render())
        await pilot.click("#ok")
        await wait_for(pilot, lambda: table.row_count == 1)
        assert [job.id for job in app.store.list_jobs()] == [job_ids[1]], "the cancelled job stays"

        await pilot.press("X")
        await wait_for(pilot, lambda: bool(messages))
        assert messages[-1] == "No job is done."
        assert not isinstance(app.screen, ConfirmDialog)


async def test_patch_a_done_job(paths: Paths, tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_app(paths, worker)
    app.store.ensure_queue("hold", on_failure=OnFailure.STOP)
    app.store.update_queue("hold", paused=True)  # the job must stay pending
    (tmp_path / "v.264").write_bytes(b"")
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.264"),),
    )
    job_id = app.store.add_job("hold", spec, [(TaskKind.VIDEO, "video")])
    app.store.set_task_state(job_id, 0, State.DONE)
    app.store.set_job_state(job_id, State.DONE)
    messages = notifications(app, monkeypatch)

    def job_state() -> State | None:
        job = app.store.get_job(job_id)
        return None if job is None else job.state

    async with app.run_test(size=SIZE) as pilot:

        async def patch(text: str) -> None:
            await pilot.press("P")
            await wait_for(pilot, lambda: isinstance(app.screen, PromptDialog) and bool(app.screen.query("#value")))
            app.screen.query_one("#value", Input).value = text
            await pilot.press("enter")
            await wait_for(pilot, lambda: not isinstance(app.screen, PromptDialog))

        await connected(pilot, app)
        app.action_show_jobs()
        await wait_for(pilot, lambda: bool(app.screen.query("#jobs")))
        await patch("10..20")
        await wait_for(pilot, lambda: bool(messages))
        assert "'10..20' is not a frame range" in messages[-1]
        assert job_state() == State.DONE

        await patch("10-20")
        await wait_for(pilot, lambda: job_state() == State.PENDING)
    assert app.store.tasks(job_id)[0].patch == (FrameRange(10, 20),)


async def test_save_job_as_file_from_jobs_screen(paths: Paths, tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(paths, worker)
    spec = JobSpec(
        name="Ep 01: test",
        script=PATTERNS.resolve(),
        python=vs_python,
        tracks=(
            TrackSpec(node=0, encoder=EncoderSettings("fake-video", options={"crf": 18}), output=tmp_path / "v.bin"),
        ),
    )
    target = tmp_path / "saved" / "job.toml"

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        app.store.ensure_queue("hold", on_failure=OnFailure.STOP)
        await app.scheduler.set_queue_paused("hold", paused=True)
        await app.scheduler.add_job(spec, queue="hold")
        app.action_show_jobs()
        await wait_for(pilot, lambda: bool(app.screen.query("#jobs")))
        await pilot.press("s")
        await wait_for(pilot, lambda: bool(app.screen.query("#value")))
        field = app.screen.query_one("#value", Input)
        assert field.value.endswith("Ep 01_ test.toml"), "unsafe file name characters are replaced"
        field.value = str(target)
        await pilot.press("enter")
        await wait_for(pilot, target.exists)
    assert load_job_file(target, {}, FAKES) == spec


async def test_jobs_screen_explains_when_a_job_cannot_start(
    paths: Paths, tmp_path: Path, worker: Path, vs_python: Path
) -> None:
    app = make_app(paths, worker)
    app.store.ensure_queue("hold", on_failure=OnFailure.STOP)
    app.store.update_queue("hold", paused=True)
    stuck = JobSpec(
        name="stuck",
        script=PATTERNS,
        python=vs_python,
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )
    bad = JobSpec(
        name="bad",
        script=PATTERNS,
        python=tmp_path / "no-such-python.exe",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "w.bin"),),
    )

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        stuck_id = await app.scheduler.add_job(stuck, queue="hold")
        bad_id = await app.scheduler.add_job(bad)  # default queue: runs and fails before the first task
        await wait_for(
            pilot,
            lambda: (job := app.store.get_job(bad_id)) is not None and job.state == State.FAILED,
        )
        app.action_show_jobs()
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen) and bool(app.screen.query("#jobs")))
        stuck_job = app.store.get_job(stuck_id)
        assert stuck_job is not None
        jobs_screen = app.screen
        assert isinstance(jobs_screen, JobsScreen)
        assert jobs_screen.state_text(stuck_job) == "pending (queue paused)"

        def log_text() -> str:
            screen = app.screen
            if not isinstance(screen, JobDetailScreen):
                return ""
            return screen.query_one("#log", TaskLog).text

        # A job in a paused queue: the log pane says why instead of only "No log yet."
        app.push_screen(JobDetailScreen(stuck_id))
        await wait_for(pilot, lambda: isinstance(app.screen, JobDetailScreen) and bool(app.screen.query("#log")))
        detail = app.screen
        assert isinstance(detail, JobDetailScreen)
        detail._show_log(0)
        await pilot.pause(0.2)
        assert "No log yet." in log_text()
        assert "paused" in log_text()
        # The log is read-only, so the screen's keys still work when it has focus.
        detail.query_one(TaskLog).focus()
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))

        # A job that failed before its first task: the reason is in the log pane.
        app.push_screen(JobDetailScreen(bad_id))
        await wait_for(pilot, lambda: isinstance(app.screen, JobDetailScreen) and bool(app.screen.query("#log")))
        detail = app.screen
        assert isinstance(detail, JobDetailScreen)
        detail._show_log(0)
        await pilot.pause(0.2)
        assert "No log yet." in log_text()
        assert "no-such-python.exe" in log_text()


class _TaskLogApp(App[None]):
    """Only a TaskLog, filled on mount as the job detail screen does."""

    CSS = "TaskLog { border: none; padding: 0; }"

    def __init__(self, lines: Sequence[str], max_lines: int = 100) -> None:
        super().__init__()
        self._lines = lines
        self._max_lines = max_lines

    @override
    def compose(self) -> ComposeResult:
        yield TaskLog(max_lines=self._max_lines)

    def on_mount(self) -> None:
        # The text arrives before the first layout, as on the job detail screen.
        self.query_one(TaskLog).show_lines(self._lines)


async def test_task_log_copies_a_wrapped_line_as_one_line() -> None:
    command = "flac.exe" + " --option" * 12  # 116 characters, wider than the 40 columns
    app = _TaskLogApp(["=== encoder:", command])
    async with app.run_test(size=(40, 10)) as pilot:
        log = app.query_one(TaskLog)
        await pilot.pause()
        assert log.wrapped_document.height >= 4, "the command wraps over 3 rows or more"

        # Drag from the start of the command (row 1) into its third row (row 3).
        await pilot.mouse_down(log, offset=(0, 1))
        await pilot.hover(log, offset=(5, 3))
        await pilot.mouse_up(log, offset=(5, 3))
        selected = log.selected_text
        assert command.startswith(selected), "a wrapped line is copied without line breaks"
        assert selected.count("--option") >= 4, "the selection goes past the first wrap"

        await pilot.press("ctrl+c")
        assert app.clipboard == selected


async def test_task_log_keeps_the_last_lines_and_ignores_undo() -> None:
    app = _TaskLogApp(["a", "b"], max_lines=4)
    async with app.run_test(size=(40, 10)) as pilot:
        log = app.query_one(TaskLog)
        log.add_lines(["c", "d", "e"])
        assert log.text == "b\nc\nd\ne\n"

        log.focus()
        await pilot.press("ctrl+z")
        assert log.text == "b\nc\nd\ne\n", "ctrl+z must not remove log lines"


async def test_task_log_follows_new_lines_only_from_the_end() -> None:
    app = _TaskLogApp([f"line {n}" for n in range(30)])
    async with app.run_test(size=(40, 10)) as pilot:
        log = app.query_one(TaskLog)
        await pilot.pause()
        assert log.max_scroll_y > 0
        assert log.is_vertical_scroll_end, "a shown log starts at its end"

        log.add_lines(["new 1"])
        await pilot.pause()
        assert log.is_vertical_scroll_end, "at the end, the view follows new lines"

        log.scroll_home(animate=False, immediate=True)
        await pilot.pause()
        log.add_lines(["new 2"])
        await pilot.pause()
        assert log.scroll_y == 0, "after scrolling up, new lines do not move the view"


async def test_job_detail_log_survives_leaving_and_reentering_a_running_job(
    paths: Paths, tmp_path: Path, worker: Path, vs_python: Path
) -> None:
    app = make_app(paths, worker, Settings(default_python=vs_python))
    spec = JobSpec(
        name="slow",
        script=PATTERNS,
        python=vs_python,
        script_args={"frames": "400", "width": "320", "height": "240"},
        tracks=(
            TrackSpec(
                node=0,
                encoder=EncoderSettings("fake-video", options={"chunk-delay": 0.05}),
                output=tmp_path / "v.bin",
            ),
        ),
    )

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        job_id = await app.scheduler.add_job(spec)
        await wait_for(pilot, lambda: any(t.state == State.RUNNING for t in app.store.tasks(job_id)))
        log_path = app.paths.logs / f"job-{job_id}" / "task-0.log"
        # The log must be readable while the task runs (line-buffered), not only when it ends.
        await wait_for(pilot, lambda: log_path.is_file() and "===" in log_path.read_text(encoding="utf-8"), seconds=10)

        def pane_text() -> str:
            screen = app.screen
            if not isinstance(screen, JobDetailScreen):
                return ""
            return screen.query_one("#log", TaskLog).text

        app.action_show_jobs()
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen) and bool(app.screen.query("#jobs")))
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, JobDetailScreen))
        await pilot.pause(0.3)
        assert "===" in pane_text(), "the detail view shows the task log on mount"

        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, JobDetailScreen))
        await pilot.pause(0.3)
        assert "===" in pane_text(), "the task log is still there after leaving and re-entering"

        await app.scheduler.cancel_job(job_id)
        await wait_for(pilot, lambda: not app.scheduler.is_active(job_id), seconds=15)

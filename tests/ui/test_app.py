"""The menu, quitting, and the connection to the process that runs jobs."""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.command import CommandList, CommandPalette
from textual.widgets import HelpPanel

from kazesynth.config import Settings
from kazesynth.core import JobChanged, OnFailure, Paths, State
from kazesynth.ipc import ControlEvent, RemoteScheduler
from kazesynth.run import CLOSED_REASON
from kazesynth.store import Store
from kazesynth.ui.app import SHUTDOWN_SUBTITLE, KazeApp
from kazesynth.ui.dialogs import ChoiceDialog
from kazesynth.ui.screens.jobs import JobsScreen
from kazesynth.ui.screens.menu import MainMenu
from kazesynth.ui.screens.presets import PresetsScreen
from kazesynth.ui.screens.queues import QueuesScreen
from kazesynth.ui.screens.settings import SettingsScreen

from ..helpers import FAKES, PowerRecorder, SchedulerRecorder, failing_spec, slow_spec
from .helpers import HOSTS, SIZE, choose, connected, header_ready, make_app, notifications, slow_patterns_spec, wait_for


async def test_menu_and_slash_commands(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        assert isinstance(app.screen, MainMenu)
        # The menu: first entry is /jobs.
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(app.screen, MainMenu))

        # Slash commands open the same sections.
        def only_hit_is(name: str) -> bool:
            if not isinstance(app.screen, CommandPalette):
                return False
            hits = app.screen.query_one(CommandList)
            return hits.option_count == 1 and f"/{name}" in str(hits.get_option_at_index(0).prompt)

        for name, screen in (("queues", QueuesScreen), ("presets", PresetsScreen), ("settings", SettingsScreen)):
            await pilot.press("slash", *name)
            await wait_for(pilot, lambda name=name: only_hit_is(name))
            await pilot.press("enter")
            await wait_for(pilot, lambda screen=screen: isinstance(app.screen, screen))
            await header_ready(pilot, app)
        # Opening a section from another section does not stack screens.
        assert [type(s).__name__ for s in app.screen_stack[1:]] == ["MainMenu", "SettingsScreen"]


async def test_question_mark_toggles_the_key_panel(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_jobs()
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))
        await header_ready(pilot, app)
        await pilot.press("question_mark")
        await wait_for(pilot, lambda: bool(app.screen.query(HelpPanel)))
        await pilot.press("question_mark")
        await wait_for(pilot, lambda: not app.screen.query(HelpPanel))


async def test_quit_with_a_running_job_saves_why_it_stopped(
    paths: Paths, tmp_path: Path, worker: Path, vs_python: Path
) -> None:
    app = make_app(paths, worker)
    spec = slow_patterns_spec(vs_python, tmp_path / "v.bin")

    # Record whether the app was still running when the job sent its final state.
    running_at_stop: list[bool] = []
    assert app.scheduler._on_event is not None
    forward = app.scheduler._on_event

    def spy(event: ControlEvent) -> None:
        if isinstance(event, JobChanged) and event.state == State.CANCELLED:
            running_at_stop.append(app.is_running)
        forward(event)

    app.scheduler._on_event = spy

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        job_id = await app.scheduler.add_job(spec)
        await wait_for(pilot, lambda: any(t.state == State.RUNNING for t in app.store.tasks(job_id)))
        await pilot.press("ctrl+q")
        await choose(pilot, app, "stop")
        await wait_for(pilot, lambda: app.scheduler.active_count == 0, seconds=15)

    # The job stopped before the app began to shut down, so its screens still existed.
    assert running_at_stop == [True]
    job = app.store.get_job(job_id)
    assert job is not None
    assert (job.state, job.reason) == (State.CANCELLED, CLOSED_REASON)
    task = app.store.tasks(job_id)[0]
    assert (task.state, task.reason) == (State.CANCELLED, CLOSED_REASON)
    # An event after shutdown, when no screen is left, is ignored.
    assert not app.screen_stack
    app._on_scheduler_event(JobChanged(job_id, State.CANCELLED))


async def test_quit_can_keep_jobs_running_in_the_background(
    paths: Paths, tmp_path: Path, worker: Path, vs_python: Path
) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        job_id = await app.scheduler.add_job(slow_spec(vs_python, tmp_path))
        await wait_for(pilot, lambda: app.scheduler.is_active(job_id))

        # "Stay" closes the dialog only.
        await pilot.press("ctrl+q")
        await choose(pilot, app, "stay")
        await wait_for(pilot, lambda: not isinstance(app.screen, ChoiceDialog))
        assert app.is_running

        await pilot.press("ctrl+q")
        await choose(pilot, app, "keep")
        await wait_for(pilot, lambda: not app.is_running)

    # The app is gone; the job still runs in the other process.
    job = app.store.get_job(job_id)
    assert job is not None
    assert job.state == State.RUNNING
    assert len(HOSTS) == 1
    assert not HOSTS[0].done()


async def test_quit_can_shut_down_when_done(
    paths: Paths,
    tmp_path: Path,
    worker: Path,
    vs_python: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_power: PowerRecorder,
) -> None:
    app = make_app(paths, worker)
    messages = notifications(app, monkeypatch)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        job_id = await app.scheduler.add_job(slow_spec(vs_python, tmp_path))
        await wait_for(pilot, lambda: app.scheduler.is_active(job_id))

        # Where the computer cannot shut down, the app stays open and says why.
        fake_power.supported = False
        await pilot.press("ctrl+q")
        await choose(pilot, app, "shutdown")
        await wait_for(pilot, lambda: any("Windows and Linux only" in m for m in messages))
        assert app.is_running

        fake_power.supported = True
        await pilot.press("ctrl+q")
        await choose(pilot, app, "shutdown")
        await wait_for(pilot, lambda: not app.is_running)

    # The process that runs jobs still runs, and will shut the computer down.
    assert len(HOSTS) == 1
    assert not HOSTS[0].done()
    recorder = SchedulerRecorder()
    client = RemoteScheduler(paths, on_event=recorder)
    assert await client.connect(start=False)
    await recorder.wait_until(lambda: client.shutdown_when_done)
    await client.close()


async def test_shutdown_command(
    paths: Paths,
    tmp_path: Path,
    worker: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_power: PowerRecorder,
) -> None:
    app = make_app(paths, worker)
    messages = notifications(app, monkeypatch)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        await pilot.press("slash", *"shutdown", "enter")
        await wait_for(pilot, lambda: app.sub_title == SHUTDOWN_SUBTITLE)
        assert app.scheduler.shutdown_when_done
        await app.action_toggle_shutdown()
        assert app.sub_title == ""
        assert messages[-1] == "The computer stays on."

        # Once a job is done, the process starts the shutdown and exits. The app connects to a new one.
        await app.action_toggle_shutdown()
        await app.scheduler.add_job(failing_spec(tmp_path))
        await wait_for(pilot, lambda: any("The computer shuts down in 60 seconds" in m for m in messages))
        await wait_for(pilot, lambda: len(HOSTS) == 2 and app.scheduler.info is not None)
        assert fake_power.calls[-1] == "shutdown"
        assert not any("Lost the connection" in m for m in messages)
        assert app.sub_title == ""


async def test_reconnects_when_the_process_that_runs_jobs_stops(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        first = app.scheduler.info
        assert first is not None
        await app.scheduler.stop()  # as if `kaze stop` ran in another terminal
        await wait_for(pilot, lambda: app.scheduler.info is not None and app.scheduler.info != first)
        assert len(HOSTS) == 2, "a new process was started"
        app.store.ensure_queue("default", on_failure=OnFailure.STOP)
        await app.scheduler.update_queue("default", concurrency=3)
        queue = app.store.get_queue("default")
        assert queue is not None
        assert queue.concurrency == 3


async def test_cannot_start_the_process_that_runs_jobs(paths: Paths, worker: Path) -> None:
    class Exited:
        def poll(self) -> int | None:
            return 1

    def start(paths: Paths) -> Exited:
        paths.daemon_log.parent.mkdir(parents=True, exist_ok=True)
        paths.daemon_log.write_text("boom\n", encoding="utf-8")
        return Exited()

    app = KazeApp(paths, Settings(), {}, Store(paths.database, FAKES), worker, adapters=FAKES, start=start)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: not app.is_running)
    assert app.return_code == 1


@pytest.mark.parametrize(("height", "shown"), [(24, False), (45, True)])
async def test_menu_logo_hides_on_short_terminals(paths: Paths, worker: Path, height: int, shown: bool) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=(100, height)) as pilot:
        await wait_for(pilot, lambda: isinstance(app.screen, MainMenu))
        assert app.screen.query_one("#logo").display is shown


@pytest.mark.parametrize("width", [80, 140])
async def test_screens_render_at_small_and_large_sizes(paths: Paths, worker: Path, width: int) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=(width, 30)) as pilot:
        for action in (
            app.action_show_jobs,
            app.action_show_queues,
            app.action_show_presets,
            app.action_show_settings,
            app.action_new_job,
        ):
            action()
            await pilot.pause()
            assert app.screen.is_attached


def test_progress_bar_fills_in_half_cells_and_turns_green_when_full(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    # The shape alone shows the progress: a table's cursor row paints all cells one color.
    assert app.progress_bar(0.0, 10).plain == "─" * 10
    assert app.progress_bar(0.25, 10).plain == "━━╾" + "─" * 7
    assert all(len(app.progress_bar(n / 100, 12)) == 12 for n in range(-10, 111))

    primary, success = app.theme_color("$primary"), app.theme_color("$success")
    half = app.progress_bar(0.5, 4)
    assert [(span.end - span.start, str(span.style)) for span in half.spans[:1]] == [(2, primary)]
    full = app.progress_bar(1.5, 4)  # more than 1 is drawn as full
    assert full.plain == "━━━━"
    assert str(full.spans[0].style) == success

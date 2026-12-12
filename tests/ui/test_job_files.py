"""Jobs from files: import a job file, or add many jobs from a job template with /batch."""

from __future__ import annotations

from pathlib import Path

import pytest
from textual.widgets import Input, Select, SelectionList, Static

from kazesynth.config.presets import save_preset
from kazesynth.core.model import EncoderSettings, OnFailure
from kazesynth.core.paths import Paths
from kazesynth.ui.dialogs import PromptDialog
from kazesynth.ui.screens.batch import BatchScreen
from kazesynth.ui.screens.jobs import JobsScreen
from kazesynth.ui.screens.menu import MainMenu

from .helpers import SIZE, connected, header_ready, make_app, notifications, wait_for


async def test_import_uses_the_project_of_the_job_file(
    paths: Paths, tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tui_project, job_project = tmp_path / "a", tmp_path / "b"
    tui_project.mkdir()
    (tui_project / "kaze.toml").write_text(
        '[presets.show]\ntool = "fake-video"\noptions = { crf = 1 }\n[presets.tui-only]\ntool = "fake-video"\n',
        encoding="utf-8",
    )
    job_project.mkdir()
    (job_project / "kaze.toml").write_text(
        '[presets.show]\ntool = "fake-video"\noptions = { crf = 2 }\n', encoding="utf-8"
    )
    for name, preset in (("ep01", "show"), ("ep02", "tui-only")):
        (job_project / f"{name}.toml").write_text(
            f'script = "{name}.vpy"\n[[track]]\nnode = 0\npreset = "{preset}"\n', encoding="utf-8"
        )
    app = make_app(paths, worker, project_dir=tui_project)
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)  # the job must stay pending
    messages = notifications(app, monkeypatch)

    async def prompt() -> Input:
        await wait_for(pilot, lambda: isinstance(app.screen, PromptDialog) and bool(app.screen.query("#value")))
        return app.screen.query_one("#value", Input)

    async def answer(value: str) -> None:
        dialog = app.screen
        (await prompt()).value = value
        await pilot.press("enter")
        await wait_for(pilot, lambda: app.screen is not dialog)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        assert app.presets["show"].options == {"crf": 1}

        app.action_import_job()
        await answer(str(job_project / "ep01.toml"))
        assert (await prompt()).value == "default"
        await answer("night")
        await wait_for(pilot, lambda: len(app.store.list_jobs()) == 1)
        job = app.store.list_jobs()[0]
        assert job.queue == "night"
        assert job.spec.tracks[0].encoder.options == {"crf": 2}
        assert any(message.startswith("Queue 'night' is paused") for message in messages)

        # Escape on the queue prompt adds nothing.
        app.action_import_job()
        await answer(str(job_project / "ep01.toml"))
        await prompt()
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, PromptDialog))
        assert len(app.store.list_jobs()) == 1

        # Like `kaze add`, the job file cannot use the presets of the TUI's project.
        app.action_import_job()
        await answer(str(job_project / "ep02.toml"))
        await wait_for(pilot, lambda: any("unknown preset 'tui-only'" in message for message in messages))
        assert not isinstance(app.screen, PromptDialog)  # no queue prompt for a file that does not load
        assert len(app.store.list_jobs()) == 1


async def test_batch_adds_the_selected_jobs_of_a_template(
    paths: Paths, tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "show"
    project.mkdir()
    (project / "kaze.toml").write_text(
        '[jobs.show]\nname = "Show - {ep}"\nscript = "ep{ep}.vpy"\nqueue = "night"\n'
        '[[jobs.show.track]]\nnode = 0\npreset = "fv"\n'
        '[jobs.movie]\nscript = "movie.vpy"\n[[jobs.movie.track]]\nnode = 0\ntool = "fake-audio"\n',
        encoding="utf-8",
    )
    for name in ("ep01.vpy", "ep02.vpy", "ep10.vpy"):
        (project / name).write_text("", encoding="utf-8")
    app = make_app(paths, worker, project_dir=project)
    # /batch reads the presets again, so "fv" must be on disk too.
    save_preset(app.paths.presets_dir, "fv", EncoderSettings("fake-video"))
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)  # the jobs must stay pending
    messages = notifications(app, monkeypatch)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        app.action_batch_jobs()
        await wait_for(pilot, lambda: isinstance(app.screen, BatchScreen) and bool(app.screen.query("#batch-jobs")))
        screen = app.screen
        jobs = screen.query_one("#batch-jobs", SelectionList)
        assert screen.query_one("#template", Select).value == "movie"
        await wait_for(pilot, lambda: jobs.option_count == 1)
        assert screen.query_one("#queue", Input).value == "default"

        screen.query_one("#template", Select).value = "show"
        await wait_for(pilot, lambda: jobs.option_count == 3)
        assert screen.query_one("#queue", Input).value == "night", "the queue of the template"
        assert "Show - 10" in str(jobs.get_option_at_index(2).prompt), "found from the files, in natural order"

        values = screen.query_one("#values", Input)
        values.value = "ep=01..03,"
        await wait_for(pilot, lambda: jobs.option_count == 0)
        assert "empty value" in str(screen.query_one("#batch-error", Static).render())

        values.value = "ep=01..03"
        await wait_for(pilot, lambda: jobs.option_count == 3)
        jobs.deselect(1)
        screen.query_one("#queue", Input).focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))

        assert [(job.spec.name, job.queue) for job in app.store.list_jobs()] == [
            ("Show - 01", "night"),
            ("Show - 03", "night"),
        ]
        assert "2 job(s) added to queue night." in messages
        await header_ready(pilot, app)


async def test_batch_without_a_template(
    paths: Paths, tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "show"
    project.mkdir()
    (project / "kaze.toml").write_text('[presets.a]\ntool = "fake-video"\n', encoding="utf-8")
    app = make_app(paths, worker, project_dir=project)
    messages = notifications(app, monkeypatch)

    async with app.run_test(size=SIZE) as pilot:
        app.action_batch_jobs()
        await pilot.pause()
        assert isinstance(app.screen, MainMenu)
        assert messages == [f"No job template: add a [jobs.<name>] table to {(project / 'kaze.toml').resolve()}."]

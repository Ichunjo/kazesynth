"""The settings screen and the theme."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

from textual.widgets import Checkbox, DataTable, Input, Select

from kazesynth.config import Settings
from kazesynth.model import OnDone
from kazesynth.paths import Paths
from kazesynth.ui.dialogs import ConfirmDialog, PromptDialog
from kazesynth.ui.screens.settings import SettingsScreen

from .helpers import SIZE, make_app, wait_for


async def test_settings_save_asks_before_dropping_comments(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    Settings().save(app.paths.settings_file)
    with app.paths.settings_file.open("a", encoding="utf-8") as file:
        file.write("# my note\n")

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_settings()
        await pilot.pause()
        app.screen.query_one("#max-parallel", Input).value = "2"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog))
        await pilot.click("#ok")
        await wait_for(pilot, lambda: app.settings.max_parallel_jobs == 2)
    data = tomllib.loads(app.paths.settings_file.read_text(encoding="utf-8"))
    assert data["max_parallel_jobs"] == 2


async def test_settings_save_keep_awake(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_settings()
        await pilot.pause()
        app.screen.query_one("#keep-awake", Checkbox).value = False
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: not app.settings.keep_awake)
    data = tomllib.loads(app.paths.settings_file.read_text(encoding="utf-8"))
    assert data["keep_awake"] is False


async def test_settings_save_on_done(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_settings()
        await pilot.pause()
        app.screen.query_one("#on-done", Select).value = "paused"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.settings.on_done is OnDone.PAUSED)
    data = tomllib.loads(app.paths.settings_file.read_text(encoding="utf-8"))
    assert data["on_done"] == "paused"


async def test_settings_save_error_does_not_close_the_app(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    app.paths.settings_file.mkdir(parents=True)  # a folder in its place, so writing fails

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_settings()
        await pilot.pause()
        app.screen.query_one("#max-parallel", Input).value = "2"
        await pilot.press("ctrl+s")
        await pilot.pause(0.3)
        assert app.is_running
        assert isinstance(app.screen, SettingsScreen)
        assert app.settings.max_parallel_jobs == 0


async def test_settings_tools_table_edits_and_checks_paths(paths: Paths, worker: Path) -> None:
    quoted = f'"{sys.executable}"'
    app = make_app(paths, worker, Settings(tools={"mkvmerge": quoted, "custom": "no-such-tool"}))

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_settings()
        await pilot.pause()
        table = app.screen.query_one("#tools", DataTable)
        assert [key.value for key in table.rows] == ["fake-audio", "fake-video", "mkvmerge", "custom"]
        assert str(table.get_cell("fake-video", "path")) == f"{sys.executable} in PATH"
        assert str(table.get_cell("mkvmerge", "status")) == "not found"

        # Enter opens a dialog. The quotes go, and the status changes at once.
        table.focus()
        table.move_cursor(row=table.get_row_index("mkvmerge"))
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, PromptDialog))
        assert app.screen.query_one("#value", Input).value == quoted
        await pilot.press("enter")
        await wait_for(pilot, lambda: str(table.get_cell("mkvmerge", "path")) == sys.executable)
        assert str(table.get_cell("mkvmerge", "status")) == "found"

        # Delete unsets a path. A tool that is not known then has no row.
        table.move_cursor(row=table.get_row_index("custom"))
        await pilot.press("delete")
        await wait_for(pilot, lambda: table.row_count == 3)

        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.settings.tools == {"mkvmerge": sys.executable})
    data = tomllib.loads(app.paths.settings_file.read_text(encoding="utf-8"))
    assert data["tools"] == {"mkvmerge": sys.executable}


def test_theme_defaults_and_falls_back(paths: Paths, worker: Path) -> None:
    assert make_app(paths, worker).theme == "catppuccin-frappe"
    assert make_app(paths, worker, Settings(theme="nord")).theme == "nord"
    assert make_app(paths, worker, Settings(theme="bogus")).theme == "catppuccin-frappe"


async def test_settings_theme_select_previews_and_persists(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_settings()
        await pilot.pause()
        theme = app.screen.query_one("#theme", Select)
        assert theme.value == "catppuccin-frappe"
        theme.value = "nord"
        await pilot.pause()
        assert app.theme == "nord"  # previewed at once, not saved yet
        assert app.settings.theme is None
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.settings.theme == "nord")
        assert app.theme == "nord"
    data = tomllib.loads(app.paths.settings_file.read_text(encoding="utf-8"))
    assert data["theme"] == "nord"

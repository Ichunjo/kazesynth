"""The presets list and the preset editor."""

from __future__ import annotations

import math
import tomllib
from pathlib import Path

import pytest
from textual.geometry import Region
from textual.widgets import DataTable, Input, OptionList, Select, Static, TextArea

from kazesynth.adapters import ADAPTERS, OptionValue, options_to_args
from kazesynth.config import save_preset
from kazesynth.model import EncoderSettings
from kazesynth.paths import Paths
from kazesynth.ui.base import selected_row_key
from kazesynth.ui.dialogs import ChoiceDialog, ConfirmDialog, PromptDialog
from kazesynth.ui.screens.presets import ARGS_WIDTH, PresetEditScreen, PresetsScreen

from .helpers import SIZE, make_app, notifications, wait_for


async def test_create_and_delete_preset(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_presets()
        await pilot.pause()
        app.push_screen(PresetEditScreen(None))
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, PresetEditScreen)
        screen.query_one("#name", Input).value = "x265-test"
        table = screen.query_one("#known", DataTable)
        table.focus()

        # A number opens a prompt.
        table.move_cursor(row=table.get_row_index("crf"))
        # The help line under the table follows the cursor.
        help_line = screen.query_one("#option-help", Static)
        await wait_for(pilot, lambda: str(help_line.render()).startswith("crf: Constant quality"))
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, PromptDialog))
        app.screen.query_one("#value", Input).value = "15.5"
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(crf := screen._values.get("crf"), float) and math.isclose(crf, 15.5))
        # A bool flips. Unset counts as false.
        table.move_cursor(row=table.get_row_index("cutree"))
        cutree = screen._values.get("cutree") is not True
        await pilot.press("enter")
        await wait_for(pilot, lambda: screen._values.get("cutree") is cutree)
        # A choice opens a list.
        table.move_cursor(row=table.get_row_index("me"))
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, ChoiceDialog))
        app.screen.query_one("#choices", OptionList).highlighted = 2
        await pilot.press("enter")
        await wait_for(pilot, lambda: screen._values.get("me") == 2)
        assert "umh" in str(table.get_cell("me", "value"))
        # delete unsets, so x265 uses its own default.
        table.move_cursor(row=table.get_row_index("rskip"))
        await pilot.press("delete")
        assert "rskip" not in screen._values

        screen.query_one("#extra", TextArea).text = '--no-sao --asm avx512\n--qpfile "C:\\path with spaces\\q.txt"'
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: isinstance(app.screen, PresetsScreen))

        path = app.paths.presets_dir / "x265-test.toml"
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        assert data["tool"] == "x265"
        assert data["extra_args"] == ["--no-sao", "--asm", "avx512", "--qpfile", "C:\\path with spaces\\q.txt"]
        options = data["options"]
        assert (options["crf"], options["cutree"], options["me"]) == (15.5, cutree, 2)
        assert "rskip" not in options
        assert "x265-test" in app.presets

        table = app.screen.query_one("#presets", DataTable)
        table.move_cursor(row=table.get_row_index("x265-test"))
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog))
        await pilot.click("#ok")
        await wait_for(pilot, lambda: not path.exists())
        assert "x265-test" not in app.presets


async def test_options_table_is_redrawn_when_the_tool_dropdown_changes(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)

    # At this size the dropdown repaints the table before it measures its new rows.
    async with app.run_test(size=(100, 40)) as pilot:
        app.push_screen(PresetEditScreen(None))
        await pilot.pause()
        table = app.screen.query_one("#known", DataTable)
        tool = app.screen.query_one("#tool", Select)
        tool.focus()
        await pilot.press("enter")
        await pilot.pause()
        tools = sorted(ADAPTERS)
        await pilot.press(*["up"] * (tools.index(str(tool.value)) - tools.index("qaac")))
        await pilot.press("enter")
        await wait_for(pilot, lambda: tool.value == "qaac")
        await pilot.pause(0.2)
        # Drawn with the new widths at once, without a focus change: no option name is cut.
        lines = [strip.text for strip in table.render_lines(Region(0, 0, table.size.width, table.row_count + 1))]
        for spec in ADAPTERS["qaac"].known_options:
            assert any(line.startswith(f" {spec.name} ") for line in lines), (spec.name, lines)


async def test_edit_preset_moves_options_without_a_row_to_extra_args(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    options: dict[str, OptionValue] = {"crf": 18, "scenecut": 40, "no-fast-pskip": True, "mbtree": False}
    preset = EncoderSettings("x264", options=options, extra_args=("--qpfile", "q.txt"))
    path = save_preset(app.paths.presets_dir, "mine", preset)

    async with app.run_test(size=SIZE) as pilot:
        app.reload_presets()
        app.push_screen(PresetEditScreen("mine"))
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, PresetEditScreen)
        assert screen._values == {"crf": 18, "mbtree": False}
        assert screen.query_one("#extra", TextArea).text == "--scenecut\n40\n--no-fast-pskip\n--qpfile\nq.txt"
        table = screen.query_one("#known", DataTable)
        assert str(table.get_cell("trellis", "value")) == "unset"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is not screen)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data == {
        "tool": "x264",
        "options": {"crf": 18, "mbtree": False},
        "extra_args": ["--scenecut", "40", "--no-fast-pskip", "--qpfile", "q.txt"],
    }


async def test_copy_preset_creates_a_new_preset(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    preset = EncoderSettings("x264", binary="x264.exe", options={"crf": 18}, extra_args=("--qpfile", "q.txt"))
    original = save_preset(app.paths.presets_dir, "mine", preset)
    content = original.read_text(encoding="utf-8")

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_presets()
        await pilot.pause()
        table = app.screen.query_one("#presets", DataTable)
        table.move_cursor(row=table.get_row_index("mine"))
        await pilot.press("c")
        await wait_for(pilot, lambda: isinstance(app.screen, PresetEditScreen))
        screen = app.screen
        assert isinstance(screen, PresetEditScreen)
        name = screen.query_one("#name", Input)
        assert name.value == "mine-copy"
        assert not name.disabled
        assert screen._values == {"crf": 18}
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: isinstance(app.screen, PresetsScreen))

    assert original.read_text(encoding="utf-8") == content
    copy = tomllib.loads((app.paths.presets_dir / "mine-copy.toml").read_text(encoding="utf-8"))
    assert copy == {"tool": "x264", "binary": "x264.exe", "options": {"crf": 18}, "extra_args": ["--qpfile", "q.txt"]}


async def test_presets_list_shows_all_arguments_under_the_table(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    x265 = ADAPTERS["x265"]
    long = EncoderSettings("x265", options=x265.recommended_options(), extra_args=("--qpfile", "q.txt"))
    save_preset(app.paths.presets_dir, "long", long)
    save_preset(app.paths.presets_dir, "short", EncoderSettings("x264", options={"crf": 18}))
    save_preset(app.paths.presets_dir, "bare", EncoderSettings("flac"))
    expected = " ".join([*options_to_args(long.options, x265.known_options), "--qpfile", "q.txt"])
    assert len(expected) > ARGS_WIDTH

    async with app.run_test(size=SIZE) as pilot:
        app.reload_presets()
        app.action_show_presets()
        await pilot.pause()
        screen = app.screen
        table = screen.query_one("#presets", DataTable)
        panel = screen.query_one("#preset-args-text", Static)

        # The row is cut, so the table never scrolls sideways. The panel shows everything.
        table.move_cursor(row=table.get_row_index("long"))
        await wait_for(pilot, lambda: str(panel.render()) == expected)
        lines = [strip.text for strip in table.render_lines(Region(0, 0, table.size.width, table.row_count + 1))]
        row = next(line for line in lines if line.startswith(" long "))
        assert row.rstrip().endswith("…")
        assert table.max_scroll_x == 0

        table.move_cursor(row=table.get_row_index("short"))
        await wait_for(pilot, lambda: str(panel.render()) == "--crf 18")
        table.move_cursor(row=table.get_row_index("bare"))
        await wait_for(pilot, lambda: str(panel.render()).startswith("No arguments"))

        async def leave_and_come_back() -> None:
            app.push_screen(PresetEditScreen(None))
            await pilot.pause()
            await pilot.press("escape")
            await wait_for(pilot, lambda: app.screen is screen)

        # An edit of the highlighted preset shows in the panel.
        save_preset(app.paths.presets_dir, "bare", EncoderSettings("flac", options={"threads": 2}))
        await leave_and_come_back()
        await wait_for(pilot, lambda: str(panel.render()) == "--threads 2")
        # With no presets left, the panel is empty.
        for path in app.paths.presets_dir.glob("*.toml"):
            path.unlink()
        await leave_and_come_back()
        await wait_for(pilot, lambda: table.row_count == 0)
        assert str(panel.render()) == ""


async def test_presets_list_keeps_the_cursor_on_the_edited_preset(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    for name in ("a", "b", "c"):
        save_preset(app.paths.presets_dir, name, EncoderSettings("x264", options={"crf": 18}))

    async with app.run_test(size=SIZE) as pilot:
        app.reload_presets()
        app.action_show_presets()
        await pilot.pause()
        table = app.screen.query_one("#presets", DataTable)

        table.move_cursor(row=table.get_row_index("c"))
        await pilot.press("e")
        await wait_for(pilot, lambda: isinstance(app.screen, PresetEditScreen))
        app.screen.query_one("#extra", TextArea).text = "--qpfile\nq.txt"
        await pilot.press("ctrl+s")
        # The edited row shows the new argument once the list is rebuilt.
        await wait_for(pilot, lambda: "--qpfile" in str(table.get_cell("c", "args")))
        assert selected_row_key(table) == "c"

        # After a delete, the cursor stays on the same row, so it is on the next preset.
        table.move_cursor(row=table.get_row_index("b"))
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog))
        await pilot.click("#ok")
        await wait_for(pilot, lambda: table.row_count == 2)
        assert selected_row_key(table) == "c"


async def test_new_preset_does_not_silently_replace_a_file(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    original = save_preset(app.paths.presets_dir, "mine", EncoderSettings("x264", options={"crf": 18}))
    content = original.read_text(encoding="utf-8")

    async with app.run_test(size=SIZE) as pilot:
        app.push_screen(PresetEditScreen(None))
        await pilot.pause()
        app.screen.query_one("#name", Input).value = "mine"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog))
        await pilot.press("escape")
        await pilot.pause()
    assert original.read_text(encoding="utf-8") == content


async def test_delete_preset_with_a_name_the_editor_would_refuse(paths: Paths, worker: Path) -> None:
    app = make_app(paths, worker)
    path = app.paths.presets_dir / "my preset.toml"
    path.parent.mkdir(parents=True)
    path.write_text('tool = "x265"\n', encoding="utf-8")

    async with app.run_test(size=SIZE) as pilot:
        app.reload_presets()
        app.action_show_presets()
        await pilot.pause()
        table = app.screen.query_one("#presets", DataTable)
        table.move_cursor(row=table.get_row_index("my preset"))
        await pilot.press("x")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmDialog))
        await pilot.click("#ok")
        await wait_for(pilot, lambda: not path.exists())


async def test_project_presets_are_listed_but_never_changed(
    paths: Paths,
    tmp_path: Path,
    worker: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "show"
    project.mkdir()
    project_file = project / "kaze.toml"
    project_file.write_text(
        '[presets.mine]\ntool = "x264"\noptions = { crf = 20 }\n[presets.audio]\ntool = "flac"\n', encoding="utf-8"
    )
    content = project_file.read_text(encoding="utf-8")
    app = make_app(paths, worker, project_dir=project)
    save_preset(app.paths.presets_dir, "mine", EncoderSettings("x264", options={"crf": 18}))
    save_preset(app.paths.presets_dir, "other", EncoderSettings("x265"))
    warnings = notifications(app, monkeypatch)

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_presets()
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, PresetsScreen)
        title = screen.query_one("#presets-title", Static)
        assert str(project_file.resolve()) in str(title.render())
        table = screen.query_one("#presets", DataTable)
        await wait_for(pilot, lambda: table.row_count == 3)
        sources = {name: table.get_cell(name, "source") for name in ("audio", "mine", "other")}
        assert sources == {"audio": "project", "mine": "project, hides global", "other": "global"}
        assert app.presets["mine"] == EncoderSettings("x264", options={"crf": 20})

        # Edit and delete only show a message.
        table.move_cursor(row=table.get_row_index("mine"))
        await pilot.press("e")
        await wait_for(pilot, lambda: len(warnings) == 1)
        table.move_cursor(row=table.get_row_index("audio"))
        await pilot.press("x")
        await wait_for(pilot, lambda: len(warnings) == 2)
        assert all("Change it in that file" in warning for warning in warnings)
        assert app.screen is screen

        # A copy starts from the project preset and saves a global preset.
        table.move_cursor(row=table.get_row_index("mine"))
        await pilot.press("c")
        await wait_for(pilot, lambda: isinstance(app.screen, PresetEditScreen))
        assert app.screen.query_one("#name", Input).value == "mine-copy"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is screen)
        copy = tomllib.loads((app.paths.presets_dir / "mine-copy.toml").read_text(encoding="utf-8"))
        assert copy["options"] == {"crf": 20}

        # An edit saves the global file, so it starts from the global preset.
        edit = PresetEditScreen("mine")
        app.push_screen(edit)
        await pilot.pause()
        assert edit._values == {"crf": 18}

    assert project_file.read_text(encoding="utf-8") == content


async def test_project_preset_follows_its_base(paths: Paths, tmp_path: Path, worker: Path) -> None:
    project = tmp_path / "show"
    project.mkdir()
    (project / "kaze.toml").write_text(
        '[presets.fv]\npreset = "fv"\noptions = { crf = 22 }\n[presets.grain]\npreset = "fv"\noptions = { aq = 1 }\n',
        encoding="utf-8",
    )
    app = make_app(paths, worker, project_dir=project)
    # On disk, the same "fv" preset that make_app gives the app.
    save_preset(app.paths.presets_dir, "fv", EncoderSettings("fake-video"))

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_presets()
        await pilot.pause()
        table = app.screen.query_one("#presets", DataTable)
        await wait_for(pilot, lambda: table.row_count == 2)
        assert table.get_cell("fv", "source") == "project, hides global, based on fv"
        assert table.get_cell("grain", "source") == "project, based on fv"
        assert app.presets["grain"] == EncoderSettings("fake-video", options={"crf": 22, "aq": 1})

        save_preset(app.paths.presets_dir, "fv", EncoderSettings("fake-video", options={"preset": "slow"}))
        app.reload_presets()
        assert app.presets["fv"].options == {"preset": "slow", "crf": 22}
        assert app.presets["grain"].options == {"preset": "slow", "crf": 22, "aq": 1}

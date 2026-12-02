"""TUI tests with Textual's headless Pilot."""

from __future__ import annotations

import asyncio
import sys
import time
import tomllib
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from pathlib import Path
from typing import ClassVar, override

import pytest
from textual.app import App, ComposeResult
from textual.command import CommandList, CommandPalette
from textual.coordinate import Coordinate
from textual.geometry import Region
from textual.pilot import Pilot
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Input,
    OptionList,
    ProgressBar,
    Select,
    SelectionList,
    Static,
    TextArea,
)

from kazesynth.adapters import ADAPTERS, Adapter, OptionValue, options_to_args
from kazesynth.config import Settings, save_preset
from kazesynth.jobfile import load_job_file
from kazesynth.model import (
    EncoderSettings,
    ExtraInput,
    JobRecord,
    JobSpec,
    MuxSpec,
    OnFailure,
    State,
    TaskKind,
    TrackMeta,
    TrackSpec,
)
from kazesynth.paths import Paths
from kazesynth.runner import Progress
from kazesynth.scheduler import CLOSED_REASON, JobChanged, SchedulerEvent, TaskChanged, TaskOutput
from kazesynth.server import serve_jobs
from kazesynth.store import Store
from kazesynth.ui.app import KazeApp
from kazesynth.ui.base import selected_row_key
from kazesynth.ui.dialogs import ChoiceDialog, ConfirmDialog, ExtraInputDialog, PromptDialog
from kazesynth.ui.screens.batch import BatchScreen
from kazesynth.ui.screens.jobs import JobDetailScreen, JobsScreen, TaskLog
from kazesynth.ui.screens.menu import MainMenu
from kazesynth.ui.screens.new_job import NewJobScreen
from kazesynth.ui.screens.presets import ARGS_WIDTH, PresetEditScreen, PresetsScreen
from kazesynth.ui.screens.queues import QueuesScreen
from kazesynth.ui.screens.settings import SettingsScreen
from kazesynth_worker.protocol import AudioNodeInfo, NodeInfo, OutputFormat, VideoNodeInfo

TESTS_DIR = Path(__file__).parent


class _Fake(Adapter):
    name: ClassVar[str] = "fake"
    input_format: ClassVar[OutputFormat] = OutputFormat.Y4M
    default_binary: ClassVar[str] = sys.executable
    extension: ClassVar[str] = ".bin"

    @override
    def build_args(
        self,
        binary: str,
        output: Path,
        node: NodeInfo,
        *,
        options: Mapping[str, OptionValue],
        extra_args: Sequence[str],
    ) -> list[str]:
        return [binary, str(TESTS_DIR / "fake_encoder.py"), *options_to_args(options), "--output", str(output)]


class FakeVideo(_Fake):
    name = "fake-video"


class FakeAudio(_Fake):
    name = "fake-audio"
    input_format = OutputFormat.W64


FAKES: dict[str, Adapter] = {"fake-video": FakeVideo(), "fake-audio": FakeAudio()}
SIZE = (140, 45)  # the default terminal size for the app tests


_HOSTS: list[asyncio.Task[None]] = []
"""Processes that run jobs, started by the apps of the current test (see ``make_app``)."""


class _Running:
    def poll(self) -> int | None:
        return None


@pytest.fixture(autouse=True)
async def stop_hosts() -> AsyncGenerator[None]:
    yield
    for task in _HOSTS:
        task.cancel()
    await asyncio.gather(*_HOSTS, return_exceptions=True)
    _HOSTS.clear()


def make_app(
    tmp_path: Path,
    worker: Path,
    settings: Settings | None = None,
    project_dir: Path | None = None,
) -> KazeApp:
    """An app whose "background process" runs in the test's event loop, with the fake encoders."""
    root = tmp_path / "home"
    paths = Paths(config=root / "config", data=root / "data", cache=root / "cache", logs=root / "logs")
    config = settings or Settings()
    store = Store(paths.database, FAKES)
    presets = {"fv": EncoderSettings("fake-video"), "fa": EncoderSettings("fake-audio")}

    def start_host(paths: Paths) -> _Running:
        host = serve_jobs(paths, config, worker, background=True, grace=60, adapters=FAKES)
        _HOSTS.append(asyncio.create_task(host))
        return _Running()

    return KazeApp(paths, config, presets, store, worker, adapters=FAKES, start=start_host, project_dir=project_dir)


async def connected(pilot: Pilot[None], app: KazeApp) -> None:
    """Wait until the app is connected to the process that runs jobs."""
    await wait_for(pilot, lambda: app.scheduler.info is not None)


async def wait_for(pilot: Pilot[None], condition: Callable[[], bool], seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        await pilot.pause(0.05)


async def header_ready(pilot: Pilot[None], app: KazeApp) -> None:
    """
    Wait until the header of the top screen has set its title.

    When ``Header`` mounts, it queues title updates on the app and on the screen (``call_next``).
    If the app stops before they run, Textual raises ``NoMatches``, because it only ignores ``NoScreen``.
    So a test that ends just after a new screen opens waits for this first.
    """

    def title_shown() -> bool:
        titles = app.screen.query("HeaderTitle")
        return bool(titles) and app.title in str(titles.first(Static).content)

    # A shown title means the header has mounted and queued all its updates.
    await wait_for(pilot, title_shown)
    # Each queue runs in order, so the updates have run once these markers have.
    done: set[str] = set()
    app.call_next(done.add, "app")
    app.screen.call_next(done.add, "screen")
    await wait_for(pilot, lambda: len(done) == 2)


async def test_menu_and_slash_commands(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)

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


async def test_new_job_wizard_runs_the_job(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(tmp_path, worker, Settings(default_python=vs_python))
    out = tmp_path / "out"

    async with app.run_test(size=SIZE) as pilot:
        app.action_new_job()
        await wait_for(pilot, lambda: isinstance(app.screen, NewJobScreen) and bool(app.screen.query("#script")))
        screen = app.screen
        assert isinstance(screen, NewJobScreen)

        # 1. Script and arguments.
        screen.query_one("#script", Input).value = str(TESTS_DIR / "scripts" / "patterns.vpy")
        screen.query_one("#args", TextArea).text = "frames=4\nwidth=64\nheight=48"
        screen.query_one("#script", Input).focus()
        await pilot.press("enter")

        # 2. The default_python setting is offered and validated; select it.
        # A venv above the script may also be offered, so look for the configured one.
        pythons = screen.query_one("#pythons", OptionList)

        def configured() -> int | None:
            for index, candidate in enumerate(screen._candidates):
                if candidate.python == vs_python and candidate.info is not None:
                    return index
            return None

        await wait_for(pilot, lambda: configured() is not None)
        pythons.highlighted = configured()
        await pilot.click("#python-next")

        # 3. The probe lists both outputs; the presets are chosen by default.
        nodes = screen.query_one("#nodes", DataTable)
        await wait_for(pilot, lambda: nodes.row_count == 2)
        assert [screen._choices[i].encoder_label for i in (0, 1)] == ["preset fv", "preset fa"]
        assert all(screen._choices[i].use for i in (0, 1))
        await pilot.press("l")
        await pilot.press(*"jpn", "enter")
        await pilot.pause()
        assert screen._choices[0].meta.language == "jpn"
        screen._submit_nodes()
        await pilot.pause()

        # 4. Output: no mux (fake encoders), custom folder.
        screen.query_one("#folder", Input).value = str(out)
        screen.query_one("#mux", Checkbox).value = False
        screen._add_job()
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))

        jobs = app.store.list_jobs()
        assert len(jobs) == 1
        spec = jobs[0].spec
        assert spec.python == vs_python
        assert spec.script_args == {"frames": "4", "width": "64", "height": "48"}
        assert [t.output.name for t in spec.tracks] == ["patterns_0.bin", "patterns_1.bin"]
        assert spec.tracks[0].meta.language == "jpn"

        await wait_for(pilot, lambda: app.store.list_jobs()[0].state == State.DONE)
        assert (out / "patterns_0.bin").exists()
        assert (out / "patterns_1.bin").exists()
        assert app.store.interpreter_for((TESTS_DIR / "scripts").resolve()) == vs_python


async def test_delete_queue(tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch) -> None:

    app = make_app(tmp_path, worker)
    app.store.ensure_queue("empty", on_failure=OnFailure.STOP)
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)  # the job must stay pending
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )
    app.store.add_job("night", spec, [])
    warnings: list[str] = []

    def notify(message: str, **_: object) -> None:
        warnings.append(message)

    monkeypatch.setattr(app, "notify", notify)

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


async def test_queues_and_jobs_show_progress_bars(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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
        app._on_scheduler_event(TaskChanged(encoding, 0, State.RUNNING))
        app._on_scheduler_event(TaskOutput(encoding, 0, Progress(frame=50, total=100, fps=10.0, encoder=None)))
        expected = "━" * 6 + "─" * 6 + "  50.0% · 50/100 · 10.00 fps"
        await wait_for(pilot, lambda: str(jobs.get_cell(str(encoding), "progress")) == expected)

        # Job detail: a ProgressBar widget that fills the space between the two labels.
        app.push_screen(JobDetailScreen(encoding))
        await wait_for(pilot, lambda: isinstance(app.screen, JobDetailScreen) and bool(app.screen.query("#progress")))
        detail = app.screen
        bar = detail.query_one("#progress-bar", ProgressBar)
        text = detail.query_one("#progress-text", Static)
        await wait_for(pilot, lambda: bar.percentage == 0.5 and str(text.render()) == " 50.0% · 50/100 · 10.00 fps")
        assert str(detail.query_one("#progress-task", Static).render()) == "Task 0"
        assert bar.size.width > SIZE[0] // 2

        # Without a running task, the progress line is hidden.
        app._on_scheduler_event(JobChanged(encoding, State.DONE))
        await wait_for(pilot, lambda: not detail.query_one("#progress").display)


async def test_create_and_delete_preset(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)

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
        await wait_for(pilot, lambda: screen._values.get("crf") == 15.5)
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


async def test_options_table_is_redrawn_when_the_tool_dropdown_changes(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)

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


async def test_edit_preset_moves_options_without_a_row_to_extra_args(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
    options: dict[str, OptionValue] = {"crf": 18, "keyint": 240, "no-fast-pskip": True, "mbtree": False}
    preset = EncoderSettings("x264", options=options, extra_args=("--qpfile", "q.txt"))
    path = save_preset(app.paths.presets_dir, "mine", preset)

    async with app.run_test(size=SIZE) as pilot:
        app.reload_presets()
        app.push_screen(PresetEditScreen("mine"))
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, PresetEditScreen)
        assert screen._values == {"crf": 18, "mbtree": False}
        assert screen.query_one("#extra", TextArea).text == "--keyint\n240\n--no-fast-pskip\n--qpfile\nq.txt"
        table = screen.query_one("#known", DataTable)
        assert str(table.get_cell("trellis", "value")) == "unset"
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: app.screen is not screen)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data == {
        "tool": "x264",
        "options": {"crf": 18, "mbtree": False},
        "extra_args": ["--keyint", "240", "--no-fast-pskip", "--qpfile", "q.txt"],
    }


async def test_copy_preset_creates_a_new_preset(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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


async def test_presets_list_shows_all_arguments_under_the_table(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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


async def test_presets_list_keeps_the_cursor_on_the_edited_preset(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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


async def test_new_preset_does_not_silently_replace_a_file(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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


async def test_settings_save_asks_before_dropping_comments(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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


async def test_settings_save_error_does_not_close_the_app(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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


async def test_settings_tools_table_edits_and_checks_paths(tmp_path: Path, worker: Path) -> None:
    quoted = f'"{sys.executable}"'
    app = make_app(tmp_path, worker, Settings(tools={"mkvmerge": quoted, "custom": "no-such-tool"}))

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


def test_theme_defaults_and_falls_back(tmp_path: Path, worker: Path) -> None:
    assert make_app(tmp_path / "a", worker).theme == "catppuccin-frappe"
    assert make_app(tmp_path / "b", worker, Settings(theme="nord")).theme == "nord"
    assert make_app(tmp_path / "c", worker, Settings(theme="bogus")).theme == "catppuccin-frappe"


async def test_settings_theme_select_previews_and_persists(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)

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


async def test_delete_preset_with_a_name_the_editor_would_refuse(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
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
    app = make_app(tmp_path, worker, project_dir=project)
    save_preset(app.paths.presets_dir, "mine", EncoderSettings("x264", options={"crf": 18}))
    save_preset(app.paths.presets_dir, "other", EncoderSettings("x265"))
    warnings: list[str] = []

    def notify(message: str, **_: object) -> None:
        warnings.append(message)

    monkeypatch.setattr(app, "notify", notify)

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


async def test_project_preset_follows_its_global_base(tmp_path: Path, worker: Path) -> None:
    project = tmp_path / "show"
    project.mkdir()
    (project / "kaze.toml").write_text(
        '[presets.fv]\npreset = "fv"\noptions = { crf = 22 }\n[presets.grain]\npreset = "fv"\noptions = { aq = 1 }\n',
        encoding="utf-8",
    )
    app = make_app(tmp_path, worker, project_dir=project)
    # On disk, the same "fv" preset that make_app gives the app.
    save_preset(app.paths.presets_dir, "fv", EncoderSettings("fake-video"))

    async with app.run_test(size=SIZE) as pilot:
        app.action_show_presets()
        await pilot.pause()
        table = app.screen.query_one("#presets", DataTable)
        await wait_for(pilot, lambda: table.row_count == 2)
        assert table.get_cell("fv", "source") == "project, hides global, based on fv"
        assert table.get_cell("grain", "source") == "project, based on fv"
        assert app.presets["grain"] == EncoderSettings("fake-video", options={"aq": 1})

        save_preset(app.paths.presets_dir, "fv", EncoderSettings("fake-video", options={"preset": "slow"}))
        app.reload_presets()
        assert app.presets["fv"].options == {"preset": "slow", "crf": 22}
        assert app.presets["grain"].options == {"preset": "slow", "aq": 1}


async def test_import_uses_the_project_of_the_job_file(
    tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch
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
    app = make_app(tmp_path, worker, project_dir=tui_project)
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)  # the job must stay pending
    messages: list[str] = []

    def notify(message: str, **_: object) -> None:
        messages.append(message)

    monkeypatch.setattr(app, "notify", notify)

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
    tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch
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
    app = make_app(tmp_path, worker, project_dir=project)
    # /batch reads the presets again, so "fv" must be on disk too.
    save_preset(app.paths.presets_dir, "fv", EncoderSettings("fake-video"))
    app.store.ensure_queue("night", on_failure=OnFailure.STOP)
    app.store.update_queue("night", paused=True)  # the jobs must stay pending
    messages: list[str] = []

    def notify(message: str, **_: object) -> None:
        messages.append(message)

    monkeypatch.setattr(app, "notify", notify)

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


async def test_batch_without_a_template(tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "show"
    project.mkdir()
    (project / "kaze.toml").write_text('[presets.a]\ntool = "fake-video"\n', encoding="utf-8")
    app = make_app(tmp_path, worker, project_dir=project)
    messages: list[str] = []

    def notify(message: str, **_: object) -> None:
        messages.append(message)

    monkeypatch.setattr(app, "notify", notify)

    async with app.run_test(size=SIZE) as pilot:
        app.action_batch_jobs()
        await pilot.pause()
        assert isinstance(app.screen, MainMenu)
        assert messages == [f"No job template: add a [jobs.<name>] table to {(project / 'kaze.toml').resolve()}."]


def _video_node(index: int, fmt: str, problem: str | None) -> VideoNodeInfo:
    return VideoNodeInfo(
        index=index,
        kind="video",
        width=1920,
        height=1080,
        format=fmt,
        bits=10,
        fps_num=24000,
        fps_den=1001,
        num_frames=100,
        has_alpha=False,
        y4m_problem=problem,
        props={},
        zones=[],
    )


async def test_new_job_nodes_show_problems_outside_the_table(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
    problem = "Y4M needs integer YUV or GRAY, got RGBS"
    outputs: dict[int, NodeInfo] = {
        0: _video_node(0, "YUV420P10", None),
        1: _video_node(1, "RGBS", problem),
        2: AudioNodeInfo(
            index=2,
            kind="audio",
            sample_rate=48000,
            channels=2,
            channel_layout=3,
            bits=24,
            sample_type="integer",
            num_samples=4800,
            num_frames=2,
        ),
    }

    async with app.run_test(size=SIZE) as pilot:
        screen = NewJobScreen()
        app.push_screen(screen)
        await wait_for(pilot, lambda: bool(screen.query("#nodes")))
        screen._script = tmp_path / "clip.vpy"
        screen._show("step-nodes")
        screen._show_outputs(outputs)
        await pilot.pause()
        table = screen.query_one("#nodes", DataTable)
        panel = screen.query_one("#node-details", Static)

        # At a glance: the Use column and the status line name the blocked output.
        assert [str(table.get_cell(str(i), "use")) for i in (0, 1, 2)] == ["yes", "blocked", "yes"]
        assert problem not in str(table.get_cell("1", "details"))
        status = str(screen.query_one("#nodes-status", Static).render())
        assert status == "3 output(s) in clip.vpy · 1 cannot be encoded (output 1)"

        # The panel shows the highlighted output, with the reason when it is blocked.
        assert panel.display
        assert str(panel.render()) == "1920x1080 YUV420P10, 24000/1001 fps, 100 frames"
        table.move_cursor(row=1)
        await wait_for(pilot, lambda: str(panel.render()).startswith(f"Cannot be encoded: {problem}\n"))
        assert panel.border_title == "Output 1 (video)"

        # A blocked output cannot be used.
        await pilot.press("space")
        await pilot.pause()
        assert not screen._choices[1].use


async def test_edit_job_keeps_first_and_last_nodes(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
    out = tmp_path / "out"
    spec = JobSpec(
        name="ep01",
        script=tmp_path / "clip.vpy",
        tracks=(
            TrackSpec(node="last", encoder=EncoderSettings("fake-video"), output=out / "custom video.bin"),
            TrackSpec(node="first", encoder=EncoderSettings("fake-audio"), output=out / "custom audio.bin"),
        ),
    )
    outputs: dict[int, NodeInfo] = {
        0: _video_node(0, "YUV420P10", None),
        1: AudioNodeInfo(
            index=1,
            kind="audio",
            sample_rate=48000,
            channels=2,
            channel_layout=3,
            bits=24,
            sample_type="integer",
            num_samples=4800,
            num_frames=2,
        ),
        2: _video_node(2, "YUV420P10", None),
    }

    async with app.run_test(size=SIZE) as pilot:
        screen = NewJobScreen(edit=JobRecord(1, "default", spec, State.PENDING))
        app.push_screen(screen)
        await wait_for(pilot, lambda: bool(screen.query("#nodes")))
        screen._script = spec.script
        screen._python = Path(sys.executable)
        screen._show_outputs(outputs)

        # "last" is the last video output, "first" the first audio output.
        assert [index for index, choice in sorted(screen._choices.items()) if choice.use] == [1, 2]
        screen._submit_nodes()
        await wait_for(pilot, lambda: screen._step == "step-output")

        # Saving keeps the words and the job's own output paths.
        assert [(track.node, track.output) for track in screen.build_spec().tracks] == [
            ("first", out / "custom audio.bin"),
            ("last", out / "custom video.bin"),
        ]


async def test_new_job_adds_changes_and_removes_extra_mux_files(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)
    subs = tmp_path / "subs eng.ass"
    source = tmp_path / "source.mkv"
    subs.write_text("", encoding="utf-8")
    source.write_bytes(b"")

    async with app.run_test(size=SIZE) as pilot:
        screen = NewJobScreen()
        app.push_screen(screen)
        await wait_for(pilot, lambda: bool(screen.query("#extras")))
        screen._script = tmp_path / "clip.vpy"
        screen._python = Path(sys.executable)
        screen._show_outputs({0: _video_node(0, "YUV420P10", None)})
        screen._submit_nodes()
        await wait_for(pilot, lambda: screen._step == "step-output")
        extras = screen.query_one("#extras", DataTable)

        async def open_dialog(key: str) -> ExtraInputDialog:
            await pilot.press(key)
            await wait_for(pilot, lambda: isinstance(app.screen, ExtraInputDialog))
            dialog = app.screen
            assert isinstance(dialog, ExtraInputDialog)
            return dialog

        # "a" in a text field is typed (it replaces the text selected on focus), not a shortcut.
        name = screen.query_one("#name", Input)
        name.focus()
        await pilot.press("a")
        assert name.value == "a"
        assert screen.is_current
        assert not screen.check_action("remove_extra", ())

        # Add the subtitles. Quotes around the path are removed, as in the other path fields.
        extras.focus()
        dialog = await open_dialog("a")
        dialog.query_one("#path", Input).value = f'"{subs}"'
        dialog.query_one("#language", Input).value = "eng"
        dialog.query_one("#name", Input).value = "Full subtitles"
        dialog.query_one("#default", Select).value = "yes"
        dialog.query_one("#args", Input).value = '--sub-charset "0:UTF-8"'
        await pilot.press("enter")
        await wait_for(pilot, lambda: extras.row_count == 1)
        meta = TrackMeta("eng", "Full subtitles", default=True)
        assert screen._extras == [ExtraInput(subs.resolve(), 0, meta, ("--sub-charset", "0:UTF-8"))]
        cells = [str(cell) for cell in extras.get_row_at(0)]
        assert cells == ["subs eng.ass", "0", "eng", "Full subtitles", "default", "--sub-charset 0:UTF-8"]

        # A missing file keeps the dialog open.
        dialog = await open_dialog("a")
        dialog.query_one("#path", Input).value = str(tmp_path / "missing.ass")
        await pilot.press("enter")
        await pilot.pause()
        assert dialog.is_current
        dialog.query_one("#path", Input).value = str(source)
        dialog.query_one("#args", Input).value = "--no-video --no-audio"
        await pilot.press("enter")
        await wait_for(pilot, lambda: extras.row_count == 2)
        assert extras.cursor_row == 1, "the cursor goes to the new file"

        # Enter changes the file under the cursor. The dialog starts from its values.
        dialog = await open_dialog("enter")
        assert dialog.query_one("#path", Input).value == str(source.resolve())
        assert dialog.query_one("#args", Input).value == "--no-video --no-audio"
        dialog.query_one("#forced", Select).value = "no"
        dialog.query_one("#ok", Button).press()
        await wait_for(pilot, lambda: screen.is_current and str(extras.get_cell_at(Coordinate(1, 4))) != "")
        assert str(extras.get_cell_at(Coordinate(1, 4))) == "not forced"

        # Delete removes the file under the cursor.
        extras.move_cursor(row=0)
        await pilot.press("delete")
        await wait_for(pilot, lambda: extras.row_count == 1)
        spec = screen.build_spec()
        assert spec.mux is not None
        assert spec.mux.extra_inputs == (
            ExtraInput(source.resolve(), meta=TrackMeta(forced=False), args=("--no-video", "--no-audio")),
        )
        assert spec.mux.extra_args == ()

        # mkvmerge options for the whole MKV. Quotes keep spaces, backslashes stay as typed.
        mux_args = screen.query_one("#mux-args", Input)
        mux_args.value = '--no-date --global-tags "D:\\ep 01\\tags.xml"'
        spec = screen.build_spec()
        assert spec.mux is not None
        assert spec.mux.extra_args == ("--no-date", "--global-tags", "D:\\ep 01\\tags.xml")
        mux_args.value = '--global-tags "D:\\ep'
        with pytest.raises(ValueError, match="mkvmerge options"):
            screen.build_spec()
        assert screen._checked_spec() is None, "the user sees the error, the job is not added"
        mux_args.value = ""

        # Chapters and attachments. Patterns stay patterns in the job.
        chapters = tmp_path / "chapters.xml"
        chapters.write_text("<Chapters/>", encoding="utf-8")
        fonts = tmp_path / "Show [BD]" / "fonts"
        fonts.mkdir(parents=True)
        (fonts / "Main.ttf").write_bytes(b"")
        screen.query_one("#chapters", Input).value = f'"{chapters}"'
        attachments = screen.query_one("#attachments", Input)
        attachments.value = f'"{fonts / "*.ttf"}" {source}'
        spec = screen.build_spec()
        assert spec.mux is not None
        assert spec.mux.chapters == chapters.resolve()
        assert spec.mux.attachments == ((fonts / "*.ttf").resolve(), source.resolve())
        attachments.value = str(fonts / "*.otf")
        with pytest.raises(ValueError, match="Attachments: no attachment file found"):
            screen.build_spec()
        attachments.value = ""
        screen.query_one("#chapters", Input).value = str(tmp_path / "missing.xml")
        with pytest.raises(ValueError, match="Chapter file not found"):
            screen.build_spec()

        # Muxing off: no mux, so no extra files.
        screen.query_one("#mux", Checkbox).value = False
        assert screen.build_spec().mux is None


async def test_cancel_during_probe(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(tmp_path, worker)
    spec = JobSpec(
        name="slow",
        script=TESTS_DIR / "scripts" / "long.vpy",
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


async def test_quit_with_a_running_job_saves_why_it_stopped(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(tmp_path, worker)
    spec = JobSpec(
        name="slow",
        script=TESTS_DIR / "scripts" / "patterns.vpy",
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

    # Record whether the app was still running when the job sent its final state.
    running_at_stop: list[bool] = []
    assert app.scheduler._on_event is not None
    forward = app.scheduler._on_event

    def spy(event: SchedulerEvent) -> None:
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


async def choose(pilot: Pilot[None], app: KazeApp, key: str) -> None:
    """Pick ``key`` in the open ChoiceDialog."""
    await wait_for(pilot, lambda: isinstance(app.screen, ChoiceDialog))
    choices = app.screen.query_one("#choices", OptionList)
    choices.highlighted = choices.get_option_index(key)
    choices.action_select()


def _slow_spec(tmp_path: Path, vs_python: Path) -> JobSpec:
    return JobSpec(
        name="slow",
        script=TESTS_DIR / "scripts" / "long.vpy",
        python=vs_python,
        script_args={"frames": "3000"},
        tracks=(
            TrackSpec(
                node=0, encoder=EncoderSettings("fake-video", options={"chunk-delay": 0.01}), output=tmp_path / "v"
            ),
        ),
    )


async def test_quit_can_keep_jobs_running_in_the_background(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(tmp_path, worker)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        job_id = await app.scheduler.add_job(_slow_spec(tmp_path, vs_python))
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
    assert len(_HOSTS) == 1
    assert not _HOSTS[0].done()


async def test_reconnects_when_the_process_that_runs_jobs_stops(tmp_path: Path, worker: Path) -> None:
    app = make_app(tmp_path, worker)

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        first = app.scheduler.info
        assert first is not None
        await app.scheduler.stop()  # as if `kaze stop` ran in another terminal
        await wait_for(pilot, lambda: app.scheduler.info is not None and app.scheduler.info != first)
        assert len(_HOSTS) == 2, "a new process was started"
        app.store.ensure_queue("default", on_failure=OnFailure.STOP)
        await app.scheduler.update_queue("default", concurrency=3)
        queue = app.store.get_queue("default")
        assert queue is not None
        assert queue.concurrency == 3


async def test_cannot_start_the_process_that_runs_jobs(tmp_path: Path, worker: Path) -> None:
    root = tmp_path / "home"
    paths = Paths(config=root / "config", data=root / "data", cache=root / "cache", logs=root / "logs")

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
async def test_menu_logo_hides_on_short_terminals(tmp_path: Path, worker: Path, height: int, shown: bool) -> None:
    app = make_app(tmp_path, worker)

    async with app.run_test(size=(100, height)) as pilot:
        await wait_for(pilot, lambda: isinstance(app.screen, MainMenu))
        assert app.screen.query_one("#logo").display is shown


@pytest.mark.parametrize("width", [80, 140])
async def test_screens_render_at_small_and_large_sizes(tmp_path: Path, worker: Path, width: int) -> None:
    app = make_app(tmp_path, worker)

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


async def test_edit_job_keeps_what_the_wizard_does_not_show(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    # The job keeps its mux, so saving it checks for mkvmerge. The job never runs (paused queue),
    # so any existing file will do. Without it, a "tools not found" dialog blocks the save.
    app = make_app(tmp_path, worker, Settings(tools={"mkvmerge": sys.executable}))
    custom = tmp_path / "custom"
    (custom / "fonts").mkdir(parents=True)
    (custom / "fonts" / "Main.ttf").write_bytes(b"")
    (custom / "chapters.xml").write_text("<Chapters/>", encoding="utf-8")
    original = JobSpec(
        name="ep01",
        script=(TESTS_DIR / "scripts" / "patterns.vpy").resolve(),
        python=vs_python,
        script_args={"frames": "4"},
        tracks=(
            TrackSpec(
                node=0,
                encoder=EncoderSettings("fake-video", options={"chunk-delay": 0.0}),
                output=custom / "video name.bin",
                meta=TrackMeta(language="jpn", name="Main video", default=True),
            ),
        ),
        mux=MuxSpec(
            output=custom / "Episode 01 [final].mkv",
            title="Episode 01 - Title",
            extra_inputs=(ExtraInput(path=custom / "subs.ass", meta=TrackMeta(language="eng", forced=True)),),
            extra_args=("--no-date",),
            chapters=custom / "chapters.xml",
            attachments=(custom / "fonts" / "*.ttf",),
        ),
    )

    async with app.run_test(size=SIZE) as pilot:
        await connected(pilot, app)
        app.store.ensure_queue("hold", on_failure=OnFailure.STOP)
        await app.scheduler.set_queue_paused("hold", paused=True)
        job_id = await app.scheduler.add_job(original, queue="hold")

        app.action_show_jobs()
        await wait_for(pilot, lambda: bool(app.screen.query("#jobs")))
        await pilot.press("e")
        await wait_for(pilot, lambda: isinstance(app.screen, NewJobScreen) and bool(app.screen.query("#script")))
        screen = app.screen
        assert isinstance(screen, NewJobScreen)
        assert screen.query_one("#script", Input).value == str(original.script)
        assert screen.query_one("#args", TextArea).text == "frames=4"
        screen._submit_script()

        # The job's own interpreter is offered first.
        await wait_for(pilot, lambda: bool(screen._candidates) and screen._candidates[0].info is not None)
        assert screen._candidates[0].source == "set in this job"
        pythons = screen.query_one("#pythons", OptionList)
        pythons.focus()
        pythons.highlighted = 0
        await pilot.press("enter")

        nodes = screen.query_one("#nodes", DataTable)
        await wait_for(pilot, lambda: nodes.row_count == 2)
        assert screen._choices[0].use
        assert not screen._choices[1].use
        assert screen._choices[0].encoder_label == "fake-video (job settings)"
        await pilot.press("l")
        await wait_for(pilot, lambda: bool(app.screen.query("#value")))
        app.screen.query_one("#value", Input).value = "fra"
        await pilot.press("enter")
        await pilot.pause()
        screen._submit_nodes()
        await pilot.pause()
        assert screen.query_one("#name", Input).value == "ep01"
        assert screen.query_one("#mux-name", Input).value == "Episode 01 [final].mkv"
        assert screen.query_one("#mux-args", Input).value == "--no-date"
        assert screen.query_one("#chapters", Input).value == str(custom / "chapters.xml")
        assert screen.query_one("#attachments", Input).value == str(custom / "fonts" / "*.ttf")
        assert [str(cell) for cell in screen.query_one("#extras", DataTable).get_row_at(0)] == [
            "subs.ass",
            "0",
            "eng",
            "",
            "forced",
            "",
        ]
        screen._add_job()
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))
        await header_ready(pilot, app)

        job = app.store.get_job(job_id)
        assert job is not None
        assert (job.queue, job.state) == ("hold", State.PENDING)
        track = job.spec.tracks[0]
        assert track.output == custom / "video name.bin", "unchanged name and folder keep the custom path"
        assert track.meta == TrackMeta(language="fra", name="Main video", default=True)
        assert track.encoder == original.tracks[0].encoder
        assert job.spec.mux == original.mux


async def test_save_job_as_file_from_jobs_screen(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(tmp_path, worker)
    spec = JobSpec(
        name="Ep 01: test",
        script=(TESTS_DIR / "scripts" / "patterns.vpy").resolve(),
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


async def test_new_job_wizard_is_keyboard_only_and_fits_at_80x24(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(tmp_path, worker, Settings(default_python=vs_python))
    out = tmp_path / "out"

    async with app.run_test(size=(80, 24)) as pilot:
        app.action_new_job()
        await wait_for(pilot, lambda: isinstance(app.screen, NewJobScreen) and bool(app.screen.query("#script")))
        screen = app.screen
        assert isinstance(screen, NewJobScreen)

        # 1/4: Enter in the script field advances.
        screen.query_one("#script", Input).value = str(TESTS_DIR / "scripts" / "patterns.vpy")
        screen.query_one("#args", TextArea).text = "frames=4\nwidth=64\nheight=48"
        screen.query_one("#script", Input).focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: screen._step == "step-python")

        # 2/4: Enter on the interpreter list advances.
        def configured() -> int | None:
            for index, candidate in enumerate(screen._candidates):
                if candidate.python == vs_python and candidate.info is not None:
                    return index
            return None

        await wait_for(pilot, lambda: configured() is not None)
        pythons = screen.query_one("#pythons", OptionList)
        pythons.focus()
        pythons.highlighted = configured()
        await pilot.press("enter")
        await wait_for(pilot, lambda: screen._step == "step-nodes")

        # 3/4: table and Next button fit on an 80x24 screen; Enter on the table advances.
        nodes = screen.query_one("#nodes", DataTable)
        await wait_for(pilot, lambda: nodes.row_count == 2)
        await pilot.pause(0.3)
        next_button = screen.query_one("#nodes-next", Button)
        assert next_button.region.y + next_button.region.height <= app.screen.size.height
        assert next_button.region.height == 1, "buttons are one row tall"
        assert app.screen.max_scroll_y == 0, "the screen does not scroll"
        nodes.focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: screen._step == "step-output")

        # 4/4: Enter in a field adds the job, and it runs to done.
        screen.query_one("#folder", Input).value = str(out)
        screen.query_one("#mux", Checkbox).value = False
        screen.query_one("#name", Input).focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, JobsScreen))
        await wait_for(pilot, lambda: app.store.list_jobs()[0].state == State.DONE)
        assert (out / "patterns_0.bin").exists()


async def test_jobs_screen_explains_when_a_job_cannot_start(tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(tmp_path, worker)
    app.store.ensure_queue("hold", on_failure=OnFailure.STOP)
    app.store.update_queue("hold", paused=True)
    stuck = JobSpec(
        name="stuck",
        script=TESTS_DIR / "scripts" / "patterns.vpy",
        python=vs_python,
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )
    bad = JobSpec(
        name="bad",
        script=TESTS_DIR / "scripts" / "patterns.vpy",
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
    tmp_path: Path, worker: Path, vs_python: Path
) -> None:
    app = make_app(tmp_path, worker, Settings(default_python=vs_python))
    spec = JobSpec(
        name="slow",
        script=TESTS_DIR / "scripts" / "patterns.vpy",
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

"""The new job wizard, which also edits jobs."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from textual.coordinate import Coordinate
from textual.widgets import Button, Checkbox, DataTable, Input, OptionList, Select, Static, TextArea

from kazesynth.config.settings import Settings
from kazesynth.core.model import (
    EncoderSettings,
    ExtraInput,
    JobRecord,
    JobSpec,
    MuxSpec,
    OnFailure,
    State,
    TrackMeta,
    TrackSpec,
)
from kazesynth.core.paths import Paths
from kazesynth.ui.dialogs import ExtraInputDialog
from kazesynth.ui.screens.jobs import JobsScreen
from kazesynth.ui.screens.new_job import NewJobScreen
from kazesynth_worker.protocol import AudioNodeInfo, NodeInfo, VideoNodeInfo

from ..helpers import PATTERNS, SCRIPTS_DIR
from .helpers import SIZE, connected, header_ready, make_app, notifications, wait_for


async def test_new_job_wizard_runs_the_job(paths: Paths, tmp_path: Path, worker: Path, vs_python: Path) -> None:
    app = make_app(paths, worker, Settings(default_python=vs_python))
    out = tmp_path / "out"

    async with app.run_test(size=SIZE) as pilot:
        app.action_new_job()
        await wait_for(pilot, lambda: isinstance(app.screen, NewJobScreen) and bool(app.screen.query("#script")))
        screen = app.screen
        assert isinstance(screen, NewJobScreen)

        # 1. Script and arguments.
        screen.query_one("#script", Input).value = str(PATTERNS)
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
        assert app.store.interpreter_for(SCRIPTS_DIR.resolve()) == vs_python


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


async def test_new_job_nodes_show_problems_outside_the_table(
    paths: Paths, tmp_path: Path, worker: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app(paths, worker)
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
        # It is never encoded, so it shows no encoder.
        assert [str(table.get_cell(str(i), "use")) for i in (0, 1, 2)] == ["yes", "blocked", "yes"]
        assert [str(table.get_cell(str(i), "encoder")) for i in (0, 1, 2)] == ["preset fv", "", "preset fa"]
        assert problem not in str(table.get_cell("1", "details"))
        status = str(screen.query_one("#nodes-status", Static).render())
        assert status == "3 output(s) in clip.vpy · 1 cannot be encoded (output 1)"

        # The panel shows the highlighted output, with the reason when it is blocked.
        assert panel.display
        assert str(panel.render()) == "1920x1080 YUV420P10, 24000/1001 fps, 100 frames"
        table.move_cursor(row=1)
        await wait_for(pilot, lambda: str(panel.render()).startswith(f"Cannot be encoded: {problem}\n"))
        assert panel.border_title == "Output 1 (video)"

        # A blocked output cannot be used, and it has no encoder or language to choose.
        messages = notifications(app, monkeypatch)
        for key in ("space", "e", "l"):
            await pilot.press(key)
            await pilot.pause()
        assert app.screen is screen
        assert not screen._choices[1].use
        assert messages == [f"Output 1 cannot be encoded: {problem}"] * 3


async def test_edit_job_keeps_first_and_last_nodes(paths: Paths, tmp_path: Path, worker: Path) -> None:
    app = make_app(paths, worker)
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


async def test_new_job_adds_changes_and_removes_extra_mux_files(paths: Paths, tmp_path: Path, worker: Path) -> None:
    app = make_app(paths, worker)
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
        empty = screen.query_one("#extras-empty", Static)
        assert empty.display, "an empty table says so"

        async def open_dialog(key: str | None) -> ExtraInputDialog:
            """Open the dialog with a key, or with the "Add file…" button when ``key`` is None."""
            if key is None:
                screen.query_one("#add-extra", Button).press()
            else:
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
        assert not empty.display

        # The button adds a file too. A missing file keeps the dialog open.
        dialog = await open_dialog(None)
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


async def test_muxed_tracks_go_to_the_work_folder(paths: Paths, tmp_path: Path, worker: Path) -> None:
    app = make_app(paths, worker)
    out = (tmp_path / "out").resolve()

    async with app.run_test(size=SIZE) as pilot:
        screen = NewJobScreen()
        app.push_screen(screen)
        await wait_for(pilot, lambda: bool(screen.query("#work-folder")))
        screen._script = tmp_path / "clip.vpy"
        screen._python = Path(sys.executable)
        screen._show_outputs({0: _video_node(0, "YUV420P10", None)})
        screen._submit_nodes()
        await wait_for(pilot, lambda: screen._step == "step-output")
        screen.query_one("#folder", Input).value = str(out)
        work = screen.query_one("#work-folder", Input)

        def paths_of(spec: JobSpec) -> tuple[Path, Path | None]:
            return spec.tracks[0].output, spec.mux.output if spec.mux else None

        assert paths_of(screen.build_spec()) == (out / "raw" / "clip_0.bin", out / "clip.mkv"), "the default"
        work.value = "."
        assert paths_of(screen.build_spec()) == (out / "clip_0.bin", out / "clip.mkv"), "relative to the output folder"
        work.value = f'"{tmp_path / "tracks"}"'
        assert paths_of(screen.build_spec()) == ((tmp_path / "tracks").resolve() / "clip_0.bin", out / "clip.mkv")
        screen.query_one("#mux", Checkbox).value = False
        assert paths_of(screen.build_spec()) == (out / "clip_0.bin", None), "without a mux, the tracks are the result"


async def test_edit_job_moves_default_tracks_with_the_output_folder(paths: Paths, tmp_path: Path, worker: Path) -> None:
    app = make_app(paths, worker)
    out, other = (tmp_path / "out").resolve(), (tmp_path / "other").resolve()
    spec = JobSpec(
        name="ep01",
        script=tmp_path / "clip.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=out / "raw" / "ep01_0.bin"),),
        mux=MuxSpec(output=out / "ep01.mkv", title="ep01"),
    )

    async with app.run_test(size=SIZE) as pilot:
        screen = NewJobScreen(edit=JobRecord(1, "default", spec, State.PENDING))
        app.push_screen(screen)
        await wait_for(pilot, lambda: bool(screen.query("#nodes")))
        screen._script = spec.script
        screen._python = Path(sys.executable)
        screen._show_outputs({0: _video_node(0, "YUV420P10", None)})
        screen._submit_nodes()
        await wait_for(pilot, lambda: screen._step == "step-output")

        assert screen.query_one("#folder", Input).value == str(out), "the folder of the MKV"
        assert screen.query_one("#work-folder", Input).value == "", "the tracks are in the default folder"
        assert screen.build_spec().tracks == spec.tracks
        screen.query_one("#folder", Input).value = str(other)
        new = screen.build_spec()
        assert new.tracks[0].output == other / "raw" / "ep01_0.bin"
        assert new.mux is not None
        assert new.mux.output == other / "ep01.mkv"

        # Turning the mux off moves the tracks to the output folder, even with the other fields unchanged.
        screen.query_one("#folder", Input).value = str(out)
        screen.query_one("#mux", Checkbox).value = False
        assert screen.build_spec().tracks[0].output == out / "ep01_0.bin"


async def test_edit_job_keeps_what_the_wizard_does_not_show(
    paths: Paths, tmp_path: Path, worker: Path, vs_python: Path
) -> None:
    # The job keeps its mux, so saving it checks for mkvmerge. The job never runs (paused queue),
    # so any existing file will do. Without it, a "tools not found" dialog blocks the save.
    app = make_app(paths, worker, Settings(tools={"mkvmerge": sys.executable}))
    custom = tmp_path / "custom"
    (custom / "fonts").mkdir(parents=True)
    (custom / "fonts" / "Main.ttf").write_bytes(b"")
    (custom / "chapters.xml").write_text("<Chapters/>", encoding="utf-8")
    original = JobSpec(
        name="ep01",
        script=PATTERNS.resolve(),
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


async def test_new_job_wizard_is_keyboard_only_and_fits_at_80x24(
    paths: Paths, tmp_path: Path, worker: Path, vs_python: Path
) -> None:
    app = make_app(paths, worker, Settings(default_python=vs_python))
    out = tmp_path / "out"

    async with app.run_test(size=(80, 24)) as pilot:
        app.action_new_job()
        await wait_for(pilot, lambda: isinstance(app.screen, NewJobScreen) and bool(app.screen.query("#script")))
        screen = app.screen
        assert isinstance(screen, NewJobScreen)

        # 1/4: Enter in the script field advances.
        screen.query_one("#script", Input).value = str(PATTERNS)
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

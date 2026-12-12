from __future__ import annotations

import asyncio
import io
import logging
import re
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

import kazesynth.cli.cmd.log as log_command
import kazesynth.cli.cmd.queue as queue_command
import kazesynth.cli.cmd.shutdown as shutdown_command
from kazesynth.adapters import ADAPTERS
from kazesynth.cli import main
from kazesynth.cli.cmd.add import add
from kazesynth.cli.cmd.jobs import jobs as list_jobs
from kazesynth.cli.cmd.pause import pause, resume
from kazesynth.cli.cmd.retry import retry
from kazesynth.cli.console import styled_log_line
from kazesynth.cli.helpers import Printer
from kazesynth.config import (
    JOB_KEYS,
    MUX_INPUT_KEYS,
    MUX_KEYS,
    PRESET_KEYS,
    PROJECT_TEMPLATE,
    TEMPLATE,
    TRACK_KEYS,
    ProjectConfig,
    expand,
    load_job_file,
    save_preset,
    template_queue,
)
from kazesynth.core import (
    EncoderSettings,
    FrameRange,
    JobChanged,
    JobSpec,
    LogLine,
    OnFailure,
    Paths,
    Progress,
    QueueChanged,
    State,
    TaskChanged,
    TaskKind,
    TaskOutput,
    TrackSpec,
    default_paths,
)
from kazesynth.store import Store

from .helpers import FAKES, PowerRecorder, SchedulerRecorder, connected, failing_spec, slow_spec


def test_export(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec = JobSpec(
        name="job",
        script=(tmp_path / "a.vpy").resolve(),
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("x264"), output=(tmp_path / "a.264").resolve()),),
    )
    store = Store(default_paths().database, ADAPTERS)  # KAZE_HOME is a temporary folder in tests
    store.ensure_queue("default", on_failure=OnFailure.STOP)
    job_id = store.add_job("default", spec, [])
    store.close()

    target = tmp_path / "job.toml"
    assert main(["export", str(job_id), str(target)]) == 0
    assert load_job_file(target, {}, ADAPTERS) == spec

    assert main(["export", str(job_id), str(target)]) == 1, "an existing file is not replaced"
    assert "already exists" in capsys.readouterr().err
    assert main(["export", str(job_id), str(target), "--force"]) == 0


def test_template(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "job.toml"
    assert main(["template", str(target)]) == 0
    spec = load_job_file(target, {}, ADAPTERS)
    assert spec.script == (tmp_path / "script.vpy").resolve()
    assert [track.encoder.tool for track in spec.tracks] == ["x265"]

    assert main(["template", str(target)]) == 1, "an existing file is not replaced"
    assert "already exists" in capsys.readouterr().err
    assert main(["template", str(target), "--force"]) == 0


def _uncomment(text: str) -> str:
    # Commented settings start with "# key =" or "# [". Explanations are sentences.
    return "\n".join(re.sub(r"^# (?=[a-z_]+ = |\[)", "", line) for line in text.splitlines())


def test_template_settings_load_when_uncommented(tmp_path: Path) -> None:
    target = tmp_path / "job.toml"
    target.write_text(_uncomment(TEMPLATE), encoding="utf-8")
    spec = load_job_file(target, {"flac": EncoderSettings("flac")}, ADAPTERS)
    assert spec.name == "Episode 01"
    assert spec.script_args == {"episode": "01"}
    assert [track.encoder.tool for track in spec.tracks] == ["x265", "flac"]
    assert spec.mux is not None
    assert len(spec.mux.extra_inputs) == 1


def _project(folder: Path, global_presets: dict[str, EncoderSettings]) -> ProjectConfig:
    project = ProjectConfig.find(folder, global_presets)
    assert project is not None
    assert project.path == (folder / "kaze.toml").resolve()
    return project


def test_project_template(tmp_path: Path) -> None:
    assert main(["template", str(tmp_path / "kaze.toml")]) == 0
    for name in ("ep01.vpy", "ep02.vpy"):
        (tmp_path / name).write_text("", encoding="utf-8")

    project = _project(tmp_path, {})
    assert set(project.presets) == {"x265-show"}
    specs = expand(project, "show", {}, {}, ADAPTERS)  # the values come from the script files
    assert [spec.name for spec in specs] == ["show_01", "show_02"]
    assert specs[0].script == (tmp_path / "ep01.vpy").resolve()
    assert [track.encoder.tool for track in specs[0].tracks] == ["x265"]


def test_project_template_settings_load_when_uncommented(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text(_uncomment(PROJECT_TEMPLATE), encoding="utf-8")
    project = _project(tmp_path, {"x265-slow": EncoderSettings("x265", options={"preset": "slow"})})
    assert project.bases == {"x265-slow": "x265-slow", "x265-grain": "x265-show"}
    assert project.presets["x265-grain"].options == {"preset": "slower", "crf": 15, "aq-mode": 3}
    assert template_queue(project.jobs["show"]) == "show"

    [spec] = expand(project, "show", {"ep": ["01"]}, {}, ADAPTERS)
    assert spec.name == "Show - 01"
    assert spec.script_args == {"episode": "01"}
    assert [track.encoder.tool for track in spec.tracks] == ["x265", "flac"]
    assert spec.mux is not None
    assert spec.mux.output == (tmp_path / "out" / "Show - 01.mkv").resolve()
    assert len(spec.mux.extra_inputs) == 1


def _keys(tables: list[dict[str, Any]]) -> set[str]:
    return {key for table in tables for key in table}


def _assert_every_job_field(job: dict[str, Any], extra: set[str]) -> None:
    assert set(job) == JOB_KEYS | extra
    assert _keys(job["track"]) == TRACK_KEYS
    assert set(job["mux"]) == MUX_KEYS
    assert _keys(job["mux"]["input"]) == MUX_INPUT_KEYS


def test_templates_list_every_field() -> None:
    # A new field must go in both templates.
    _assert_every_job_field(tomllib.loads(_uncomment(TEMPLATE)), set())

    project = tomllib.loads(_uncomment(PROJECT_TEMPLATE))
    assert set(project) == {"presets", "jobs"}
    assert _keys(list(project["presets"].values())) == PRESET_KEYS
    _assert_every_job_field(project["jobs"]["show"], {"queue"})


def test_template_refuses_pyproject(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "pyproject.toml"
    target.write_text("[project]\n", encoding="utf-8")
    assert main(["template", str(target), "--force"]) == 1
    assert "copy its tables under [tool.kaze]" in capsys.readouterr().err
    assert target.read_text(encoding="utf-8") == "[project]\n", "the user's pyproject.toml is kept"


def test_queue_delete(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["queue", "night"]) == 0  # creates the queue
    assert main(["queue", "delete", "night"]) == 0
    assert "queue night: deleted" in capsys.readouterr().out
    assert main(["queue"]) == 0
    assert "night" not in capsys.readouterr().out

    assert main(["queue", "delete", "night"]) == 1
    assert "does not exist" in capsys.readouterr().err
    assert main(["queue", "delete", "default"]) == 1
    assert "default queue cannot be deleted" in capsys.readouterr().err
    with pytest.raises(SystemExit):  # a subcommand without its name is a usage error
        main(["queue", "delete"])


def test_queue_named_like_a_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["queue", "--", "pause"]) == 0  # after `--`, the name reaches the default command
    assert capsys.readouterr().out.startswith("pause: running")
    assert main(["queue", "resume", "pause"]) == 0
    assert capsys.readouterr().out.startswith("pause: running")


def test_stop_and_jobs_without_a_process(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["stop"]) == 0
    assert "No Kazé process is running jobs." in capsys.readouterr().out
    assert main(["jobs"]) == 0
    assert capsys.readouterr().out.startswith("No Kazé process is running jobs.")


def test_cancel_without_a_process(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("x264"), output=tmp_path / "a.264"),),
    )
    with Store(default_paths().database, ADAPTERS) as store:
        store.ensure_queue("default", on_failure=OnFailure.STOP)
        pending = store.add_job("default", spec, [(TaskKind.VIDEO, "video")])
        left_by_crash = store.add_job("default", spec, [(TaskKind.VIDEO, "video")])
        store.set_job_state(left_by_crash, State.RUNNING)
        store.set_task_state(left_by_crash, 0, State.RUNNING)

    assert main(["cancel", str(pending), str(left_by_crash), "999"]) == 1, "job 999 cannot be cancelled"
    captured = capsys.readouterr()
    assert f"job {pending}: cancelled" in captured.out
    assert f"job {left_by_crash}: cancelled" in captured.out
    assert "Job 999 is not pending or running" in captured.err
    with Store(default_paths().database, ADAPTERS) as store:
        for job_id in (pending, left_by_crash):
            job = store.get_job(job_id)
            assert job is not None
            assert job.state == State.CANCELLED
        assert store.tasks(left_by_crash)[0].state == State.CANCELLED


def test_continue(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def stopped_job(store: Store, tool: str) -> int:
        spec = JobSpec(
            name="job",
            script=tmp_path / "a.vpy",
            tracks=(TrackSpec(node=0, encoder=EncoderSettings(tool), output=tmp_path / "a.264"),),
        )
        job_id = store.add_job("default", spec, [(TaskKind.VIDEO, "video")])
        store.set_task_state(job_id, 0, State.CANCELLED)
        store.set_job_state(job_id, State.CANCELLED)
        return job_id

    with Store(default_paths().database, ADAPTERS) as store:
        store.ensure_queue("default", on_failure=OnFailure.STOP)
        x264 = stopped_job(store, "x264")
        x265 = stopped_job(store, "x265")

    assert main(["continue", str(x264)]) == 0
    assert f"job {x264}: pending" in capsys.readouterr().out
    assert main(["continue", str(x265)]) == 1, "x265 uses open GOPs by default"
    assert "open GOPs" in capsys.readouterr().err
    with Store(default_paths().database, ADAPTERS) as store:
        assert [store.tasks(job_id)[0].state for job_id in (x264, x265)] == [State.CANCELLED, State.CANCELLED]
        job = store.get_job(x264)
        assert job is not None
        assert job.state == State.PENDING


def test_patch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "a.264").write_bytes(b"")
    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("x264"), output=tmp_path / "a.264"),),
    )
    with Store(default_paths().database, ADAPTERS) as store:
        store.ensure_queue("default", on_failure=OnFailure.STOP)
        job_id = store.add_job("default", spec, [(TaskKind.VIDEO, "video")])
        store.set_task_state(job_id, 0, State.DONE)
        store.set_job_state(job_id, State.DONE)

    assert main(["patch", str(job_id), "10-20", "50"]) == 0
    assert f"job {job_id}: pending (frames 10-20, 50 will be encoded again)" in capsys.readouterr().out
    with Store(default_paths().database, ADAPTERS) as store:
        assert store.tasks(job_id)[0].patch == (FrameRange(10, 20), FrameRange(50, 50))

    assert main(["patch", str(job_id), "10..20"]) == 1
    assert "'10..20' is not a frame range" in capsys.readouterr().err


PROJECT = """
[jobs.show]
name = "Show - {ep}"
script = "{ep}.py"
queue = "night"
[[jobs.show.track]]
node = 0
tool = "flac"
"""


def _jobs() -> list[tuple[str, str]]:
    with Store(default_paths().database, ADAPTERS) as store:
        return [(job.spec.name, job.queue) for job in store.list_jobs()]


def test_add(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "movie.toml").write_text('script = "movie.py"\n[[track]]\nnode = 0\ntool = "flac"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["add", "movie.toml", "--queue", "night"]) == 0
    assert "movie (movie.toml) added to queue night" in capsys.readouterr().out
    assert _jobs() == [("movie", "night")]


def test_add_refuses_a_template_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "kaze.toml").write_text(PROJECT, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["add", "show"]) == 1
    assert "'show' is not a file. Job templates go through `kaze batch`" in capsys.readouterr().err
    assert _jobs() == []


def test_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "kaze.toml").write_text(PROJECT, encoding="utf-8")
    (tmp_path / "03.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["batch", "show", "ep=01..02"]) == 0
    assert "Show - 01 (template show) added to queue night" in capsys.readouterr().out
    assert main(["batch", "show"]) == 0
    assert _jobs() == [
        ("Show - 01", "night"),
        ("Show - 02", "night"),
        ("Show - 03", "night"),  # found from the files
    ]

    assert main(["batch", "show", "ep=04", "--queue", "day"]) == 0
    assert _jobs()[-1] == ("Show - 04", "day"), "--queue wins over the queue of the template"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["movie"], r"kaze.toml: no job template 'movie' \(known: show\)"),
        (["show", "ep=01", "ep=02"], "ep is given twice"),
        (["show", "01..03"], "expected key=values"),
    ],
)
def test_batch_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    (tmp_path / "kaze.toml").write_text(PROJECT, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["batch", *args]) == 1
    assert re.search(message, capsys.readouterr().err)
    assert _jobs() == []


def test_batch_without_a_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["batch", "show"]) == 1
    assert "there is no kaze.toml or pyproject.toml with [tool.kaze]" in capsys.readouterr().err


def test_encode_needs_an_encoder_or_a_preset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["encode", "ep01.vpy", "--node", "0", "-o", "ep01.hevc"]) == 1
    assert "pass --encoder or --preset" in capsys.readouterr().err


def test_encode_unknown_preset(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    save_preset(paths.presets_dir, "slow", EncoderSettings("x265"))
    monkeypatch.chdir(tmp_path)

    assert main(["encode", "ep01.vpy", "--node", "0", "-o", "ep01.hevc", "--preset", "fast"]) == 1
    assert "unknown preset 'fast' (known presets: slow)" in capsys.readouterr().err


def test_encode_preset_tool_must_match_the_encoder(
    paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    save_preset(paths.presets_dir, "slow", EncoderSettings("x265"))
    monkeypatch.chdir(tmp_path)

    assert main(["encode", "ep01.vpy", "--node", "0", "-o", "ep01.hevc", "--encoder", "x264", "--preset", "slow"]) == 1
    assert "preset 'slow' uses x265, not x264" in capsys.readouterr().err


def test_run_shuts_down_when_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fake_power: PowerRecorder
) -> None:
    # The job fails at once, without VapourSynth: its Python does not exist. A failed job also counts as done.
    (tmp_path / "movie.toml").write_text(
        'script = "movie.py"\npython = "no-python.exe"\n[[track]]\nnode = 0\ntool = "flac"\n', encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    assert main(["run", "--shutdown", "movie.toml"]) == 0
    assert fake_power.calls[-1] == "shutdown"
    assert "The computer shuts down in 60 seconds" in capsys.readouterr().err


def test_printer_shows_log_records_with_their_time() -> None:
    output = io.StringIO()
    console = Console(file=output, width=200)
    logger = logging.getLogger("kazesynth.server")
    root = logging.getLogger()
    level, handlers = root.level, list(root.handlers)

    with Printer(timestamps=True, console=console):
        logger.info("settings.toml changed: reloaded")
        logger.warning("the old settings stay")
        logger.debug("not shown")
    logger.warning("not shown either: the printer is closed")

    lines = output.getvalue().splitlines()
    time = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"
    assert len(lines) == 2
    assert re.fullmatch(f"{time} settings.toml changed: reloaded", lines[0])
    assert re.fullmatch(f"{time} warning: the old settings stay", lines[1])
    assert (root.level, root.handlers) == (level, handlers)


def test_printer_can_show_only_the_progress() -> None:
    # kaze log gets its lines from the log files, so it only takes the progress from the events.
    output = io.StringIO()
    console = Console(file=output, width=200, force_terminal=True, force_interactive=True)
    printer = Printer(console=console)
    printer.progress_event(TaskOutput(3, 0, LogLine("encoder", "a line of the tool")))
    printer.progress_event(TaskOutput(3, 0, Progress(frame=12, total=24, fps=6.0, encoder=None)))
    assert "a line of the tool" not in output.getvalue()
    assert "job 3 task 0" in output.getvalue()
    assert " 12/24 frames, 6.00 fps" in output.getvalue()
    printer.stop_progress()


def test_printer_shows_what_a_job_waits_for() -> None:
    output = io.StringIO()
    console = Console(file=output, width=200, force_terminal=True, force_interactive=True)
    printer = Printer(console=console)

    def lines() -> list[str]:
        return [text.plain for text in printer._progress.values()]

    printer.progress_event(JobChanged(3, State.RUNNING))
    assert lines() == ["job 3 loading script…"]
    printer.progress_event(TaskChanged(3, 0, State.RUNNING))
    assert lines() == ["job 3 task 0 starting…"], "the job line makes way for the task line"

    printer.progress_event(TaskOutput(3, 0, Progress(frame=12, total=24, fps=6.0, encoder=None)))
    assert lines() == ["job 3 task 0 [ 50.0%] 12/24 frames, 6.00 fps, eta 0:00:02"]

    printer.progress_event(JobChanged(4, State.RUNNING))
    printer.progress_event(JobChanged(4, State.FAILED, "the script failed"))
    assert list(printer._progress) == ["job 3 task 0"], "a job that fails before its first task leaves no line"
    printer.stop_progress()


def test_run_shutdown_needs_a_job_and_a_platform(capsys: pytest.CaptureFixture[str], fake_power: PowerRecorder) -> None:
    assert main(["run", "--shutdown"]) == 0, "nothing queued, nothing to do"
    assert "shutdown" not in fake_power.calls

    fake_power.supported = False
    assert main(["run", "--shutdown"]) == 1
    assert "Windows and Linux only" in capsys.readouterr().err


# Logs, progress and the control of running jobs


def _store_job(
    states: Sequence[State],
    job_state: State,
    *,
    queue: str = "default",
    reason: str | None = None,
    logs: Mapping[int, str] | None = None,
) -> int:
    """A job with one task for each state, and these task logs."""
    paths = default_paths()
    spec = JobSpec(
        name="job",
        script=paths.data / "a.vpy",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("x264"), output=paths.data / "a.264"),),
    )
    with Store(paths.database, ADAPTERS) as store:
        store.ensure_queue(queue, on_failure=OnFailure.STOP)
        job_id = store.add_job(queue, spec, [(TaskKind.VIDEO, f"task {index}") for index in range(len(states))])
        for index, state in enumerate(states):
            store.set_task_state(job_id, index, state)
        store.set_job_state(job_id, job_state, reason)
    for index, text in (logs or {}).items():
        path = paths.task_log(job_id, index)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return job_id


def _append(job_id: int, index: int, text: str) -> None:
    with default_paths().task_log(job_id, index).open("a", encoding="utf-8", newline="\n") as file:
        file.write(text)


class Output:
    """The output of a command that runs in the test's event loop, collected as it comes."""

    def __init__(self, capsys: pytest.CaptureFixture[str]) -> None:
        self.out = ""
        self.err = ""
        self._capsys = capsys

    def read(self) -> None:
        captured = self._capsys.readouterr()
        self.out += captured.out
        self.err += captured.err

    async def wait_for(self, text: str) -> None:
        async with asyncio.timeout(10):
            while text not in self.out:
                await asyncio.sleep(0.01)
                self.read()


@pytest.mark.parametrize(
    ("states", "job_state", "logs", "shown"),
    [
        pytest.param(
            [State.DONE, State.RUNNING, State.PENDING], State.RUNNING, {0: "a\n", 1: "b\n"}, "b", id="running"
        ),
        pytest.param(
            [State.DONE, State.FAILED, State.PENDING],
            State.FAILED,
            {0: "a\n", 1: "b\n", 2: "stale\n"},
            "b",
            id="failed-next-to-a-stale-log",
        ),
        pytest.param([State.FAILED, State.DONE], State.FAILED, {0: "patch\n", 1: "old mux\n"}, "patch", id="patch"),
        pytest.param([State.DONE, State.DONE], State.DONE, {0: "a\n", 1: "mux\n"}, "mux", id="done"),
    ],
)
def test_log_shows_the_task_that_matters(
    states: list[State], job_state: State, logs: dict[int, str], shown: str, capsys: pytest.CaptureFixture[str]
) -> None:
    job_id = _store_job(states, job_state, logs=logs)
    assert main(["log", str(job_id)]) == 0
    assert capsys.readouterr().out == f"{shown}\n"


def test_log_of_one_task(capsys: pytest.CaptureFixture[str]) -> None:
    job_id = _store_job([State.DONE, State.DONE], State.DONE, logs={0: "a\n", 1: "b\n"})
    assert main(["log", str(job_id), "0"]) == 0
    assert capsys.readouterr().out == "a\n"
    assert main(["log", str(job_id), "5"]) == 1
    assert f"Job {job_id} has no task 5" in capsys.readouterr().err
    assert main(["log", "999"]) == 1
    assert "Job 999 does not exist" in capsys.readouterr().err

    started = _store_job([State.FAILED, State.PENDING], State.FAILED, logs={0: "a\n"})
    assert main(["log", str(started), "1"]) == 0
    assert capsys.readouterr().err.startswith(f"Task 1 of job {started} has no log yet.")


def test_log_lines_are_styled_like_kaze_run() -> None:
    assert styled_log_line("[x265] encoded 24 frames").style == "dim"
    assert styled_log_line("plain text").style == ""

    failed = styled_log_line("=== failed: x265 exited with code 1")
    assert failed.style == "red"
    assert [(span.start, span.end, span.style) for span in failed.spans] == [(0, 10, "bold")]

    started = styled_log_line("=== started 2026-12-09 10:00:00 +0100: video")
    assert started.style == ""
    assert [(span.start, span.end, span.style) for span in started.spans] == [(0, 11, "bold")]


def test_log_shows_the_reason_and_hints(capsys: pytest.CaptureFixture[str]) -> None:
    # A job can fail before its first task. The log of an earlier run does not hide the reason.
    failed = _store_job([State.DONE], State.FAILED, reason="No Python found", logs={0: "earlier run\n"})
    assert main(["log", str(failed)]) == 0
    captured = capsys.readouterr()
    assert captured.out == "earlier run\n"
    assert captured.err.strip() == "No Python found"

    never = _store_job([State.PENDING], State.FAILED, reason="No Python found")
    assert main(["log", str(never)]) == 0
    assert capsys.readouterr().err.splitlines() == [f"Job {never} has no log yet.", "No Python found"]

    waiting = _store_job([State.PENDING], State.PENDING, queue="night")
    with Store(default_paths().database, ADAPTERS) as store:
        store.update_queue("night", paused=True)
    assert main(["log", str(waiting)]) == 0
    assert "Queue 'night' is paused. The job starts when it resumes (kaze queue resume night)." in (
        capsys.readouterr().err
    )


async def test_log_follow_goes_through_the_tasks(capsys: pytest.CaptureFixture[str]) -> None:
    job_id = _store_job([State.RUNNING, State.PENDING], State.RUNNING, logs={0: "video\n", 1: "earlier run\n"})
    output = Output(capsys)
    follow = asyncio.create_task(log_command.log(job_id, follow=True, follow_interval=0.01))
    await output.wait_for("video\n")

    # Nothing awaits here, so for the follow, the end of the video and the whole mux happen between two reads.
    _append(job_id, 0, "video done\n")
    _append(job_id, 1, "mux\nlast line without a newline")
    with Store(default_paths().database, ADAPTERS) as store:
        store.set_task_state(job_id, 0, State.DONE)
        store.set_task_state(job_id, 1, State.DONE)
        store.set_job_state(job_id, State.DONE)

    async with asyncio.timeout(10):
        assert await follow == 0
    output.read()
    assert output.out == "video\nvideo done\nmux\nlast line without a newline\n"
    assert "No Kazé process is running jobs" in output.err


async def test_log_follow_of_a_task_waits_for_the_job(capsys: pytest.CaptureFixture[str]) -> None:
    # A continued job: its task stays failed until it runs again.
    job_id = _store_job([State.FAILED], State.PENDING, logs={0: "first run\n"})
    output = Output(capsys)
    follow = asyncio.create_task(log_command.log(job_id, 0, follow=True, follow_interval=0.01))
    await output.wait_for("first run\n")
    assert not follow.done()

    _append(job_id, 0, "second run\n")
    with Store(default_paths().database, ADAPTERS) as store:
        store.set_task_state(job_id, 0, State.DONE)
        store.set_job_state(job_id, State.DONE)
    async with asyncio.timeout(10):
        assert await follow == 0
    output.read()
    assert output.out == "first run\nsecond run\n"


async def test_log_follow_of_a_job_that_fails_before_its_first_task(capsys: pytest.CaptureFixture[str]) -> None:
    job_id = _store_job([State.PENDING], State.RUNNING)  # loading the script
    output = Output(capsys)
    follow = asyncio.create_task(log_command.log(job_id, follow=True, follow_interval=0.01))
    async with asyncio.timeout(10):
        while "has no log yet" not in output.err:
            await asyncio.sleep(0.01)
            output.read()

    with Store(default_paths().database, ADAPTERS) as store:
        store.set_job_state(job_id, State.FAILED, "No Python found")
    async with asyncio.timeout(10):
        assert await follow == 0
    output.read()
    assert output.err.count("has no log yet") == 1
    assert output.err.endswith("No Python found\n")


def test_commands_that_need_a_process(capsys: pytest.CaptureFixture[str]) -> None:
    for argv in (["pause", "1"], ["resume", "1"], ["shutdown", "on"]):
        assert main(argv) == 1, argv
        assert "No Kazé process is running jobs." in capsys.readouterr().err
    for argv in (["shutdown"], ["shutdown", "off"]):
        assert main(argv) == 0, argv
        assert capsys.readouterr().out == "No Kazé process is running jobs.\n"


def test_queue_options_without_a_process(capsys: pytest.CaptureFixture[str]) -> None:
    details = "concurrency 2, on failure: continue, on done: paused"
    argv = ["queue", "night", "--concurrency", "2", "--on-failure", "continue", "--on-done", "paused"]
    assert main(argv) == 0
    assert capsys.readouterr().out == f"night: running, {details}\n"
    assert main(["queue", "pause", "night"]) == 0
    assert capsys.readouterr().out == f"night: paused, {details}\n"

    assert main(["queue", "night", "--concurrency", "0"]) == 1
    assert "concurrency must be at least 1" in capsys.readouterr().err
    assert main(["queue", "night"]) == 0
    assert capsys.readouterr().out == f"night: paused, {details}\n", "nothing changed"
    assert main(["queue", "resume", "night"]) == 0
    assert capsys.readouterr().out == f"night: running, {details}\n"


def test_remove_counts_unknown_jobs_as_failures(capsys: pytest.CaptureFixture[str]) -> None:
    job_id = _store_job([State.DONE], State.DONE, logs={0: "a\n"})
    assert main(["remove", str(job_id), "999"]) == 1
    captured = capsys.readouterr()
    assert f"job {job_id}: removed" in captured.out
    assert "Job 999 does not exist" in captured.err
    assert not default_paths().job_logs(job_id).exists()


def test_remove_done_keeps_the_other_jobs(capsys: pytest.CaptureFixture[str]) -> None:
    first = _store_job([State.DONE], State.DONE, logs={0: "a\n"})
    failed = _store_job([State.FAILED], State.FAILED, logs={0: "b\n"})
    second = _store_job([State.DONE], State.DONE, queue="night")

    assert main(["remove", "--done"]) == 0
    assert capsys.readouterr().out == f"job {first}: removed\njob {second}: removed\n"
    with Store(default_paths().database, ADAPTERS) as store:
        assert [job.id for job in store.list_jobs()] == [failed]
    assert not default_paths().job_logs(first).exists()
    assert default_paths().job_logs(failed).exists()

    assert main(["remove", "--done"]) == 0
    assert capsys.readouterr().out == "No job is done, so nothing was removed\n"


def test_remove_needs_ids_or_done(capsys: pytest.CaptureFixture[str]) -> None:
    job_id = _store_job([State.DONE], State.DONE)
    assert main(["remove"]) == 1
    assert "Pass the IDs of the jobs to remove, or --done" in capsys.readouterr().err
    assert main(["remove", str(job_id), "--done"]) == 1
    assert "Pass job IDs or --done, not both" in capsys.readouterr().err
    with Store(default_paths().database, ADAPTERS) as store:
        assert store.get_job(job_id) is not None


async def test_shutdown_with_a_process(host: Paths, capsys: pytest.CaptureFixture[str]) -> None:
    assert await shutdown_command.shutdown("on") == 0
    assert await shutdown_command.shutdown() == 0
    assert await list_jobs() == 0
    out = capsys.readouterr().out
    assert out.count("The computer shuts down when all jobs are done.") == 2
    assert "It shuts the computer down when the jobs are done." in out

    assert await shutdown_command.shutdown("off") == 0
    assert await shutdown_command.shutdown() == 0
    assert capsys.readouterr().out.count("The computer does not shut down when the jobs are done.") == 2


async def test_retry_goes_through_the_process(host: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with Store(host.database, FAKES) as store:
        store.ensure_queue("default", on_failure=OnFailure.STOP)
        job_id = store.add_job("default", failing_spec(tmp_path), [(TaskKind.VIDEO, "video")])
        store.set_job_state(job_id, State.FAILED, "broken")
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)

    assert await retry([job_id, 999]) == 1
    # Only the process that runs jobs sends "pending". A change in the store would only show up as "running".
    await recorder.wait_until(lambda: State.PENDING in recorder.job_states(job_id))
    captured = capsys.readouterr()
    assert f"job {job_id}: pending" in captured.out
    assert "Job 999 is not failed or cancelled" in captured.err
    await client.close()


@pytest.mark.usefixtures("fake_cli_adapters")
async def test_add_and_queue_go_through_the_process(
    host: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job_file = tmp_path / "job.toml"
    job_file.write_text(
        'script = "a.vpy"\npython = "no-python.exe"\n[[track]]\nnode = 0\ntool = "fake-video"\n', encoding="utf-8"
    )
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)

    # Only the process that runs jobs sends these events.
    assert await queue_command.pause("night") == 0
    assert capsys.readouterr().out == "night: paused, concurrency 1, on failure: stop, on done: running\n"
    await recorder.wait_until(
        lambda: any(isinstance(e, QueueChanged) and e.queue.name == "night" and e.queue.paused for e in recorder.events)
    )
    assert await add([str(job_file)], queue="night") == 0
    await recorder.wait_until(
        lambda: any(isinstance(e, JobChanged) and e.state == State.PENDING for e in recorder.events)
    )
    assert "added to queue night" in capsys.readouterr().out
    await client.close()


# With VapourSynth


@pytest.mark.usefixtures("fake_cli_adapters")
async def test_jobs_pause_and_resume(
    vs_python: Path, host: Paths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)
    job_id = await client.add_job(slow_spec(vs_python, tmp_path / "out"))
    await recorder.wait_until(lambda: recorder.has_progress(job_id))

    assert await pause([job_id, 999]) == 1
    await recorder.wait_until(lambda: client.is_paused(job_id))
    assert await list_jobs() == 0
    captured = capsys.readouterr()
    assert f"job {job_id}: paused" in captured.out
    assert "Job 999 is not running" in captured.err
    task_line = next(line for line in captured.out.splitlines() if "%" in line)
    assert task_line.endswith("paused")
    assert "fps" not in task_line, "the speed is stale while paused"

    assert await resume([job_id]) == 0
    await recorder.wait_until(lambda: not client.is_paused(job_id))
    assert await resume([job_id]) == 1
    assert f"Job {job_id} is not paused" in capsys.readouterr().err

    await client.cancel_job(job_id)
    await recorder.wait_until(lambda: State.CANCELLED in recorder.job_states(job_id))
    await client.close()


@pytest.mark.usefixtures("fake_cli_adapters")
async def test_log_follow_shows_the_progress(
    vs_python: Path, host: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The progress line only shows on a terminal.
    output = io.StringIO()
    console = Console(file=output, width=200, force_terminal=True, force_interactive=True)
    monkeypatch.setattr(log_command, "out", console)
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)
    job_id = await client.add_job(slow_spec(vs_python, tmp_path / "out"))

    follow = asyncio.create_task(log_command.log(job_id, follow=True, follow_interval=0.01))
    async with asyncio.timeout(10):
        # ruff: ignore[async-busy-wait] - the console output has no event to wait on
        while " frames, " not in output.getvalue():
            await asyncio.sleep(0.01)
    await client.cancel_job(job_id)
    async with asyncio.timeout(10):
        assert await follow == 0
    assert "=== started" in output.getvalue()
    await client.close()

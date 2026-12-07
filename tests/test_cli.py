from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

from kazesynth.adapters import ADAPTERS
from kazesynth.cli import main
from kazesynth.config import PRESET_KEYS, PROJECT_TEMPLATE, ProjectConfig
from kazesynth.jobfile import JOB_KEYS, MUX_INPUT_KEYS, MUX_KEYS, TEMPLATE, TRACK_KEYS, load_job_file
from kazesynth.jobtemplate import expand, template_queue
from kazesynth.model import EncoderSettings, FrameRange, JobSpec, OnFailure, State, TaskKind, TrackSpec
from kazesynth.paths import default_paths
from kazesynth.store import Store

from .helpers import PowerRecorder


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
    assert project.bases == {"x265-slow": "x265-slow"}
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
    assert main(["queue", "night", "--delete", "--pause"]) == 1
    assert "cannot be used with other options" in capsys.readouterr().err

    assert main(["queue", "night", "--delete"]) == 0
    assert "queue night: deleted" in capsys.readouterr().out
    assert main(["queue"]) == 0
    assert "night" not in capsys.readouterr().out

    assert main(["queue", "night", "--delete"]) == 1
    assert "does not exist" in capsys.readouterr().err
    assert main(["queue", "default", "--delete"]) == 1
    assert "default queue cannot be deleted" in capsys.readouterr().err
    assert main(["queue", "--delete"]) == 1
    assert "needs a queue name" in capsys.readouterr().err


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

    assert main(["cancel", str(pending), str(left_by_crash), "999"]) == 0
    captured = capsys.readouterr()
    assert f"job {pending}: cancelled" in captured.out
    assert f"job {left_by_crash}: cancelled" in captured.out
    assert "job 999: not pending or running" in captured.err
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


def test_run_shutdown_needs_a_job_and_a_platform(capsys: pytest.CaptureFixture[str], fake_power: PowerRecorder) -> None:
    assert main(["run", "--shutdown"]) == 0, "nothing queued, nothing to do"
    assert "shutdown" not in fake_power.calls

    fake_power.supported = False
    assert main(["run", "--shutdown"]) == 1
    assert "Windows and Linux only" in capsys.readouterr().err

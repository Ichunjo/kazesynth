from __future__ import annotations

import re
from pathlib import Path

import pytest

from kazesynth.adapters import ADAPTERS
from kazesynth.cli import main
from kazesynth.jobfile import TEMPLATE, load_job_file
from kazesynth.model import EncoderSettings, JobSpec, OnFailure, State, TaskKind, TrackSpec
from kazesynth.paths import default_paths
from kazesynth.store import Store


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


def test_template_settings_load_when_uncommented(tmp_path: Path) -> None:
    # Commented settings start with "# key =" or "# [". Explanations are sentences.
    lines = [re.sub(r"^# (?=[a-z_]+ = |\[)", "", line) for line in TEMPLATE.splitlines()]
    target = tmp_path / "job.toml"
    target.write_text("\n".join(lines), encoding="utf-8")
    spec = load_job_file(target, {}, ADAPTERS)
    assert spec.name == "Episode 01"
    assert spec.script_args == {"episode": "01"}
    assert [track.encoder.tool for track in spec.tracks] == ["x265", "flac"]
    assert spec.mux is not None
    assert len(spec.mux.extra_inputs) == 1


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

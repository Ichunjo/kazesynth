from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

from kazesynth.run import envs
from kazesynth.run.workerio import WorkerError
from kazesynth.run.workerpkg import worker_path


def _make_venv(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "pyvenv.cfg").write_text("home = somewhere\n")
    python = envs.venv_python(path)
    python.parent.mkdir(parents=True)
    python.write_bytes(b"")
    return python


def test_finds_nearest_venv_first(tmp_path: Path) -> None:
    outer = _make_venv(tmp_path / ".venv")
    inner = _make_venv(tmp_path / "project" / "venv")
    script = tmp_path / "project" / "encodes" / "ep01.vpy"
    script.parent.mkdir(parents=True)
    script.write_text("")

    candidates = envs.find_candidates(script, environ={})
    assert [c.python for c in candidates] == [inner, outer]


def test_ignores_folders_without_pyvenv_cfg(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    script = tmp_path / "a.vpy"
    script.write_text("")
    assert envs.find_candidates(script, environ={}) == []


def test_active_virtual_env_comes_after_local_venvs(tmp_path: Path) -> None:
    local = _make_venv(tmp_path / "project" / ".venv")
    active = _make_venv(tmp_path / "elsewhere" / ".venv")
    script = tmp_path / "project" / "a.vpy"
    script.write_text("")

    candidates = envs.find_candidates(script, environ={"VIRTUAL_ENV": str(active.parent.parent)})
    assert [c.python for c in candidates] == [local, active]


async def test_validate_real_python(vs_python: Path, worker: Path) -> None:
    info = await envs.validate(vs_python, worker)
    assert info.python_version.startswith("3.")
    assert info.vapoursynth_version.startswith("R")


async def test_validate_missing_python(worker: Path, tmp_path: Path) -> None:
    with pytest.raises(WorkerError, match="Cannot start"):
        await envs.validate(tmp_path / "nope.exe", worker)


def test_worker_zipapp_contains_only_the_worker(tmp_path: Path) -> None:
    path = worker_path(tmp_path)
    assert worker_path(tmp_path) == path, "the same sources must reuse the same archive"
    names = zipfile.ZipFile(path).namelist()
    assert "__main__.py" in names
    assert all(name == "__main__.py" or name.startswith("kazesynth_worker/") for name in names)


def test_kaze_own_virtual_env_is_not_offered(tmp_path: Path) -> None:
    """`uv run kaze` sets VIRTUAL_ENV to Kazé's own venv; it is not the script's environment."""
    script = tmp_path / "a.vpy"
    script.write_text("")
    own = Path(sys.prefix)
    if not (own / "pyvenv.cfg").is_file():
        pytest.skip("the tests do not run in a venv")
    assert envs.find_candidates(script, environ={"VIRTUAL_ENV": str(own)}) == []

"""
Shared fixtures.

Tests that need VapourSynth run the worker in a child process, with the dev Python or ``KAZE_TEST_PYTHON``.
Byte comparison tests also need ``vspipe``.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

from kazesynth.workerpkg import worker_path

TESTS_DIR = Path(__file__).parent
SCRIPTS_DIR = TESTS_DIR / "scripts"
FIXTURES_DIR = TESTS_DIR / "fixtures"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point KAZE_HOME to a temporary folder, so no test touches the user's real files."""
    home = tmp_path_factory.mktemp("kaze-home")
    monkeypatch.setenv("KAZE_HOME", str(home))
    return home


@pytest.fixture(scope="session")
def vs_python() -> Path:
    value = os.environ.get("KAZE_TEST_PYTHON")
    if value:
        path = Path(value)
        if not path.is_file():
            pytest.fail(f"KAZE_TEST_PYTHON does not exist: {path}")
        return path
    if importlib.util.find_spec("vapoursynth") is None:
        pytest.skip("vapoursynth is not installed; run `uv sync` or set KAZE_TEST_PYTHON")
    return Path(sys.executable)


@pytest.fixture(scope="session")
def worker(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return worker_path(tmp_path_factory.mktemp("worker-cache"))


@pytest.fixture(scope="session")
def vspipe(vs_python: Path) -> str:
    found = shutil.which("vspipe", path=str(vs_python.parent)) or shutil.which("vspipe")
    if found is None:
        pytest.skip("vspipe was not found")
    return found


@pytest.fixture(scope="session")
def patterns_script() -> Path:
    return SCRIPTS_DIR / "patterns.vpy"

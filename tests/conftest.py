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
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest

from kazesynth.cli import helpers as cli_helpers
from kazesynth.core.paths import Paths, default_paths
from kazesynth.ipc import power
from kazesynth.run.workerpkg import worker_path

from .helpers import FAKES, PATTERNS, PowerRecorder, start_host, stop_host


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point KAZE_HOME to a temporary folder, so no test touches the user's real files."""
    home = tmp_path_factory.mktemp("kaze-home")
    monkeypatch.setenv("KAZE_HOME", str(home))
    return home


@pytest.fixture(autouse=True)
def fake_power(monkeypatch: pytest.MonkeyPatch) -> PowerRecorder:
    """
    Record the calls to the system, so no test keeps the real computer awake or shuts it down.

    It only works in the test process, not in the Kazé processes that ``test_robustness.py`` starts:
    those tests must never turn the shutdown on.
    """
    recorder = PowerRecorder()
    monkeypatch.setattr(power, "hold_awake", recorder.hold_awake)
    monkeypatch.setattr(power, "release_awake", recorder.release_awake)
    monkeypatch.setattr(power, "can_shut_down", recorder.can_shut_down)
    monkeypatch.setattr(power, "shut_down", recorder.shut_down)
    return recorder


@pytest.fixture
def paths(isolated_home: Path) -> Paths:
    """The app's folders, inside the temporary ``KAZE_HOME``."""
    return default_paths()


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
    return PATTERNS


@pytest.fixture
async def host(paths: Paths, worker: Path) -> AsyncGenerator[Paths]:
    task = await start_host(paths, worker)
    yield paths
    await stop_host(task)


@pytest.fixture
def fake_cli_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the CLI read jobs that use the fake tools, like the ``host`` does."""
    monkeypatch.setattr(cli_helpers, "ADAPTERS", FAKES)

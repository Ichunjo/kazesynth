"""What happens when Kazé dies, or when two Kazé instances run."""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kazesynth.adapters import ADAPTERS
from kazesynth.cli import main
from kazesynth.cli.cmd import daemon as daemon_cmd
from kazesynth.config.settings import Settings
from kazesynth.config.tools import missing_tools
from kazesynth.core.model import EncoderSettings, JobSpec, MuxSpec, OnFailure, State, TaskKind, TrackSpec
from kazesynth.core.paths import default_paths
from kazesynth.ipc.control import read_info
from kazesynth.store import InstanceLock, Store

TESTS_DIR = Path(__file__).parent
LONG = TESTS_DIR / "scripts" / "long.vpy"


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.wintypes.DWORD()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _start_supervisor(vs_python: Path, worker: Path, *extra: str) -> tuple[subprocess.Popen[str], int]:
    supervisor = subprocess.Popen(
        [sys.executable, str(TESTS_DIR / "fake_supervisor.py"), str(vs_python), str(worker), str(LONG), *extra],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert supervisor.stdout is not None
    pid = int(supervisor.stdout.readline())  # printed once the worker renders, paused
    assert _alive(pid)
    return supervisor, pid


def _wait_until_gone(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    return not _alive(pid)


def test_supervised_worker_exits_when_kaze_is_killed(vs_python: Path, worker: Path) -> None:
    supervisor, pid = _start_supervisor(vs_python, worker)
    try:
        supervisor.kill()
        supervisor.wait()
        assert _wait_until_gone(pid, timeout=10), "the worker must exit when its supervisor dies"
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGTERM)


def test_unsupervised_worker_does_not_notice(vs_python: Path, worker: Path) -> None:
    """
    The control case: without --supervised, the same worker keeps running.

    This proves the test above passes because of the stdin check, not a broken pipe.
    """
    supervisor, pid = _start_supervisor(vs_python, worker, "--unsupervised")
    try:
        supervisor.kill()
        supervisor.wait()
        # A broken pipe would end the worker within milliseconds.
        assert not _wait_until_gone(pid, timeout=1), "without --supervised the worker should still run"
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGTERM)
        _wait_until_gone(pid, timeout=5)


@pytest.mark.skipif(sys.platform != "win32", reason="checks the Windows process query helper")
def test_alive_helper(tmp_path: Path) -> None:
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert _alive(process.pid)
    finally:
        process.kill()
        process.wait()
    assert not _alive(process.pid)


def test_only_one_instance_runs_jobs(tmp_path: Path) -> None:
    path = tmp_path / "data" / "scheduler.lock"
    first = InstanceLock(path)
    assert first.try_acquire()
    assert not InstanceLock(path).try_acquire(), "a second holder is refused"
    first.release()
    second = InstanceLock(path)
    assert second.try_acquire(), "released"
    second.release()


async def test_instance_lock_acquire_waits(tmp_path: Path) -> None:
    path = tmp_path / "data" / "scheduler.lock"
    first = InstanceLock(path)
    assert first.try_acquire()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0):
            await InstanceLock(path).acquire()

    second = InstanceLock(path)
    waiter = asyncio.create_task(second.acquire())
    await asyncio.sleep(0)  # let the waiter try once and start polling
    assert not waiter.done(), "waits while another holder has the lock"
    first.release()
    async with asyncio.timeout(10):
        await waiter
    assert not InstanceLock(path).try_acquire(), "the waiter holds the lock"
    second.release()


async def test_instance_lock_free_with_zero_timeout(tmp_path: Path) -> None:
    lock = InstanceLock(tmp_path / "scheduler.lock")
    async with asyncio.timeout(0):
        await lock.acquire()  # the first try runs before the timeout can fire
    lock.release()


def test_cli_run_refuses_while_another_instance_runs(capsys: pytest.CaptureFixture[str]) -> None:
    lock = InstanceLock(default_paths().lock_file)  # KAZE_HOME is a temporary folder in tests
    assert lock.try_acquire()
    try:
        assert main(["run"]) == 1
        assert "already running" in capsys.readouterr().err
    finally:
        lock.release()
    assert main(["run"]) == 0, "nothing queued, nothing to do"


def test_missing_tools(tmp_path: Path) -> None:

    spec = JobSpec(
        name="job",
        script=tmp_path / "a.vpy",
        tracks=(
            TrackSpec(
                node=0, encoder=EncoderSettings("x265", binary=str(tmp_path / "nope.exe")), output=tmp_path / "v"
            ),
            TrackSpec(node=1, encoder=EncoderSettings("flac"), output=tmp_path / "a"),
        ),
        mux=MuxSpec(output=tmp_path / "out.mkv"),
    )
    python = sys.executable
    settings = Settings(tools={"flac": python, "mkvmerge": str(tmp_path / "missing-mkvmerge.exe")})
    assert settings.resolve_binary("flac", "flac") is not None, "an existing file from [tools] is found"
    missing = missing_tools(spec, settings, ADAPTERS)
    assert len(missing) == 2
    assert missing[0].startswith("x265 (")
    assert "nope.exe" in missing[0]
    assert missing[1].startswith("mkvmerge (")
    assert "missing-mkvmerge" in missing[1]


# The background process (`kaze daemon`) as a real process
def _kaze(*args: str) -> list[str]:
    return [sys.executable, "-m", "kazesynth", *args]


def _wait_for_daemon_file(timeout: float = 30) -> int:
    """Wait until a Kazé process can be reached. Returns its pid."""
    deadline = time.monotonic() + timeout
    while (info := read_info(default_paths().daemon_file)) is None:
        assert time.monotonic() < deadline, "the background process did not start"
        time.sleep(0.05)
    return info.pid


def test_run_in_background_outlives_the_command(capsys: pytest.CaptureFixture[str]) -> None:
    result = subprocess.run(_kaze("run", "--background"), capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr
    info = read_info(default_paths().daemon_file)
    assert info is not None
    assert info.background
    assert f"(pid {info.pid})" in result.stdout
    try:
        assert _alive(info.pid), "the background process outlives the command that started it"
        assert main(["jobs"]) == 0
        assert capsys.readouterr().out.startswith(f"Kazé is running jobs in the background (pid {info.pid})")
        assert main(["stop"]) == 0
        assert _wait_until_gone(info.pid, timeout=15)
        assert read_info(default_paths().daemon_file) is None
    finally:
        if _alive(info.pid):
            os.kill(info.pid, signal.SIGTERM)


def test_second_daemon_is_refused(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    # The second daemon runs in this process, so it can give up on the lock sooner than 5 seconds.
    monkeypatch.setattr(daemon_cmd, "LOCK_WAIT", 0.1)
    first = subprocess.Popen(_kaze("daemon", "--grace", "60"), stderr=subprocess.DEVNULL)
    try:
        _wait_for_daemon_file()
        assert main(["daemon"]) == 1
        assert "already running jobs" in capsys.readouterr().err
        assert main(["stop"]) == 0
        assert first.wait(timeout=15) == 0
    finally:
        if first.poll() is None:
            first.kill()


def test_daemon_exits_when_idle() -> None:
    daemon = subprocess.Popen(_kaze("daemon", "--grace", "0.2"), stderr=subprocess.DEVNULL)
    try:
        # No client and nothing to run: it exits when the grace time ends, without waiting for the next poll.
        assert daemon.wait(timeout=30) == 0
    finally:
        if daemon.poll() is None:
            daemon.kill()
    assert read_info(default_paths().daemon_file) is None


def test_cancel_stops_a_job_that_the_daemon_runs(vs_python: Path, tmp_path: Path) -> None:
    # The script sleeps while it loads, so the job stays "running" (probing) without an encoder.
    spec = JobSpec(
        name="sleepy",
        script=LONG,
        python=vs_python,
        script_args={"sleep": "60"},
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("x264"), output=tmp_path / "v.264"),),
    )
    with Store(default_paths().database, ADAPTERS) as store:
        store.ensure_queue("default", on_failure=OnFailure.STOP)
        job_id = store.add_job("default", spec, [(TaskKind.VIDEO, "video")])

    def state() -> State | None:
        with Store(default_paths().database, ADAPTERS) as store:
            job = store.get_job(job_id)
            return None if job is None else job.state

    def wait_for_state(expected: State, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while state() != expected:
            assert time.monotonic() < deadline, f"job {job_id} is {state()}, not {expected}"
            time.sleep(0.1)

    daemon = subprocess.Popen(_kaze("daemon", "--grace", "60"), stderr=subprocess.DEVNULL)
    try:
        wait_for_state(State.RUNNING, timeout=30)
        started = time.monotonic()
        assert main(["cancel", str(job_id)]) == 0
        wait_for_state(State.CANCELLED, timeout=15)
        assert time.monotonic() - started < 15, "cancelled at once, not after the script's sleep"
        assert main(["stop"]) == 0
        assert daemon.wait(timeout=15) == 0
    finally:
        if daemon.poll() is None:
            daemon.kill()

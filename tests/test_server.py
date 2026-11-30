"""
The process that runs jobs and its clients, in one event loop: ``serve_jobs`` and ``RemoteScheduler``.

The subprocess side (``kaze daemon``, ``kaze run --background``, ``kaze stop``) is in ``test_robustness.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from pathlib import Path
from typing import ClassVar, override

import pytest

from kazesynth.adapters import Adapter, OptionValue, options_to_args
from kazesynth.client import RemoteScheduler
from kazesynth.config import Settings
from kazesynth.control import CONTROL_VERSION, HOST, LINE_LIMIT, decode, encode, read_info
from kazesynth.exception import AlreadyRunningError, DaemonError
from kazesynth.lock import InstanceLock
from kazesynth.model import EncoderSettings, JobSpec, OnFailure, State, TrackSpec
from kazesynth.paths import Paths
from kazesynth.runner import MuxProgress, Progress
from kazesynth.scheduler import (
    CLOSED_REASON,
    JobChanged,
    JobPaused,
    QueueChanged,
    SchedulerEvent,
    TaskChanged,
    TaskOutput,
)
from kazesynth.server import serve_jobs
from kazesynth.store import Store
from kazesynth_worker.protocol import NodeInfo, OutputFormat

TESTS_DIR = Path(__file__).parent


class FakeVideo(Adapter):
    """Runs tests/fake_encoder.py, like in test_scheduler.py."""

    name: ClassVar[str] = "fake-video"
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


FAKES: dict[str, Adapter] = {"fake-video": FakeVideo()}


class Recorder:
    """Collects the events a client receives. ``wait_until`` waits for a condition on them."""

    def __init__(self) -> None:
        self.events: list[SchedulerEvent] = []
        self._wake = asyncio.Event()

    def __call__(self, event: SchedulerEvent) -> None:
        self.events.append(event)
        self._wake.set()

    async def wait_until(self, condition: Callable[[], bool], seconds: float = 30.0) -> None:
        async with asyncio.timeout(seconds):
            while not condition():
                await self._wake.wait()
                self._wake.clear()

    def job_states(self, job_id: int) -> list[State]:
        return [e.state for e in self.events if isinstance(e, JobChanged) and e.job_id == job_id]

    def has_progress(self, job_id: int) -> bool:
        return any(
            isinstance(e, TaskOutput) and e.job_id == job_id and isinstance(e.event, Progress | MuxProgress)
            for e in self.events
        )


def make_paths(tmp_path: Path) -> Paths:
    root = tmp_path / "home"
    return Paths(config=root / "config", data=root / "data", cache=root / "cache", logs=root / "logs")


async def start_host(paths: Paths, worker: Path, *, grace: float | None = 60.0) -> asyncio.Task[None]:
    """Run ``serve_jobs`` as a task. Returns once clients can connect."""
    host = asyncio.create_task(
        serve_jobs(paths, Settings(), worker, background=True, grace=grace, adapters=FAKES, poll_interval=0.05)
    )
    async with asyncio.timeout(10):
        while read_info(paths.daemon_file) is None:
            if host.done():
                host.result()  # raises the error that stopped it
            await asyncio.sleep(0.01)
    return host


async def stop_host(host: asyncio.Task[None]) -> None:
    host.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await host


@pytest.fixture
async def host(tmp_path: Path, worker: Path) -> AsyncGenerator[Paths]:
    paths = make_paths(tmp_path)
    task = await start_host(paths, worker)
    yield paths
    await stop_host(task)


async def connected(paths: Paths, recorder: Recorder | None = None) -> RemoteScheduler:
    client = RemoteScheduler(paths, on_event=recorder or Recorder())
    assert await client.connect(start=False)
    return client


def _slow_spec(vs_python: Path, out: Path) -> JobSpec:
    """One video track that takes a few seconds."""
    return JobSpec(
        name="slow",
        script=TESTS_DIR / "scripts" / "long.vpy",
        python=vs_python,
        script_args={"frames": "3000"},
        tracks=(
            TrackSpec(node=0, encoder=EncoderSettings("fake-video", options={"chunk-delay": 0.01}), output=out / "v"),
        ),
    )


def _failing_spec(tmp_path: Path) -> JobSpec:
    """A job that fails at once, without VapourSynth: its Python does not exist."""
    return JobSpec(
        name="broken",
        script=tmp_path / "a.vpy",
        python=tmp_path / "no-python.exe",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )


async def test_requests_and_events(host: Paths, tmp_path: Path) -> None:
    recorder = Recorder()
    client = await connected(host, recorder)
    info = client.info
    assert info is not None
    assert info.background

    job_id = await client.add_job(_failing_spec(tmp_path))
    await recorder.wait_until(lambda: State.FAILED in recorder.job_states(job_id))
    assert recorder.job_states(job_id) == [State.PENDING, State.RUNNING, State.FAILED]
    await recorder.wait_until(lambda: any(isinstance(e, QueueChanged) and e.queue.paused for e in recorder.events))
    assert not client.is_active(job_id)

    with pytest.raises(ValueError, match="is not failed or cancelled"):
        await client.retry_job(999)
    await client.update_queue("default", concurrency=2, on_failure=OnFailure.CONTINUE)
    await client.remove_job(job_id)

    with Store(host.database, FAKES) as store:
        assert store.get_job(job_id) is None
        queue = store.get_queue("default")
        assert queue is not None
        assert (queue.concurrency, queue.on_failure) == (2, OnFailure.CONTINUE)
    await client.close()
    with pytest.raises(DaemonError, match="Not connected"):
        await client.retry_job(job_id)


async def test_leaving_the_block_closes_the_connection(host: Paths) -> None:
    async with RemoteScheduler(host) as client:
        assert await client.connect(start=False) is not None
    assert client.info is None
    with pytest.raises(DaemonError, match="Not connected"):
        await client.retry_job(1)


async def test_bad_hello_is_refused(host: Paths) -> None:
    info = read_info(host.daemon_file)
    assert info is not None
    for hello in (
        {"op": "hello", "token": "wrong", "version": CONTROL_VERSION},
        {"op": "hello", "token": info.token, "version": CONTROL_VERSION + 1},
    ):
        reader, writer = await asyncio.open_connection(HOST, info.port, limit=LINE_LIMIT)
        writer.write(encode(hello))
        assert "error" in decode(await reader.readline())
        assert await reader.readline() == b"", "the server closes the connection"
        writer.close()


async def test_connect_without_a_host(tmp_path: Path) -> None:
    paths = make_paths(tmp_path)

    class Exited:
        def poll(self) -> int | None:
            return 1

    started: list[Paths] = []

    def start(paths: Paths) -> Exited:
        started.append(paths)
        paths.daemon_log.parent.mkdir(parents=True, exist_ok=True)
        paths.daemon_log.write_text("boom: cannot start\n", encoding="utf-8")
        return Exited()

    client = RemoteScheduler(paths, start_daemon=start)
    assert not await client.connect(start=False)
    assert not started, "without start, nothing is started"
    with pytest.raises(DaemonError, match="boom: cannot start"):
        await client.connect(start=True)
    assert started == [paths]


async def test_connect_starts_a_host(tmp_path: Path, worker: Path) -> None:
    paths = make_paths(tmp_path)
    tasks: list[asyncio.Task[None]] = []

    class Running:
        def poll(self) -> int | None:
            return None

    def start(paths: Paths) -> Running:
        tasks.append(
            asyncio.create_task(serve_jobs(paths, Settings(), worker, background=True, grace=60, adapters=FAKES))
        )
        return Running()

    client = RemoteScheduler(paths, start_daemon=start)
    assert await client.connect(start=True)
    assert len(tasks) == 1
    await client.stop()
    await tasks[0]


async def test_stop_ends_the_host(tmp_path: Path, worker: Path) -> None:
    paths = make_paths(tmp_path)
    task = await start_host(paths, worker)
    client = await connected(paths)
    await client.stop()
    async with asyncio.timeout(10):
        await task
    assert read_info(paths.daemon_file) is None
    lock = InstanceLock(paths.lock_file)
    assert lock.try_acquire(), "the lock is released"
    lock.release()


async def test_only_one_host(host: Paths, worker: Path) -> None:
    with pytest.raises(AlreadyRunningError, match="already running jobs"):
        await serve_jobs(host, Settings(), worker, background=True, adapters=FAKES)


async def test_idle_host_waits_for_its_clients(tmp_path: Path, worker: Path) -> None:
    paths = make_paths(tmp_path)
    task = await start_host(paths, worker, grace=0.2)
    client = await connected(paths)
    with pytest.raises(TimeoutError):
        # Longer than the grace time: a connected client keeps the host alive.
        async with asyncio.timeout(1.0):
            await asyncio.shield(task)
    await client.close()
    async with asyncio.timeout(10):
        await task
    assert read_info(paths.daemon_file) is None


async def test_without_grace_an_idle_host_returns(tmp_path: Path, worker: Path) -> None:
    paths = make_paths(tmp_path)
    async with asyncio.timeout(10):
        await serve_jobs(paths, Settings(), worker, background=False, adapters=FAKES)
    assert read_info(paths.daemon_file) is None


# With VapourSynth --


async def test_pause_cancel_and_replay(vs_python: Path, host: Paths, tmp_path: Path) -> None:
    first = Recorder()
    client = await connected(host, first)
    job_id = await client.add_job(_slow_spec(vs_python, tmp_path / "out"))
    await first.wait_until(lambda: first.has_progress(job_id))
    assert client.is_active(job_id)
    await client.pause_job(job_id)
    assert client.is_paused(job_id)

    # A client that connects late gets the state of the running job at once.
    late = Recorder()
    other = await connected(host, late)
    await late.wait_until(lambda: other.is_paused(job_id))
    assert other.is_active(job_id)
    assert late.events[0] == JobChanged(job_id, State.RUNNING)
    assert any(isinstance(e, TaskChanged) and e.state == State.RUNNING for e in late.events)
    assert late.has_progress(job_id)
    assert late.events[-1] == JobPaused(job_id, paused=True)

    await other.resume_job(job_id)
    await first.wait_until(lambda: not client.is_paused(job_id))
    await other.cancel_job(job_id)
    for recorder in (first, late):
        await recorder.wait_until(lambda r=recorder: State.CANCELLED in r.job_states(job_id))
    assert not client.is_active(job_id)
    await client.close()
    await other.close()


async def test_stop_cancels_running_jobs(vs_python: Path, tmp_path: Path, worker: Path) -> None:
    paths = make_paths(tmp_path)
    task = await start_host(paths, worker)
    recorder = Recorder()
    client = await connected(paths, recorder)
    job_id = await client.add_job(_slow_spec(vs_python, tmp_path / "out"))
    await recorder.wait_until(lambda: recorder.has_progress(job_id))
    await client.stop()
    async with asyncio.timeout(10):
        await task
    with Store(paths.database, FAKES) as store:
        job = store.get_job(job_id)
        assert job is not None
        assert (job.state, job.reason) == (State.CANCELLED, CLOSED_REASON)

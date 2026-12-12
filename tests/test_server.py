"""
The process that runs jobs and its clients, in one event loop: ``serve_jobs`` and ``RemoteScheduler``.

The subprocess side (``kaze daemon``, ``kaze run --background``, ``kaze stop``) is in ``test_robustness.py``.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

import pytest

from kazesynth.config.settings import Settings
from kazesynth.core.events import JobChanged, JobPaused, QueueChanged, TaskChanged
from kazesynth.core.exception import AlreadyRunningError, DaemonError
from kazesynth.core.model import FrameRange, OnDone, OnFailure, Shutdown, State
from kazesynth.core.paths import Paths
from kazesynth.ipc.client import RemoteScheduler
from kazesynth.ipc.control import (
    CONTROL_VERSION,
    HOST,
    LINE_LIMIT,
    ControlEvent,
    ControlInfo,
    ShutdownChanged,
    decode,
    encode,
    read_info,
    write_info,
)
from kazesynth.ipc.server import JobServer, serve_jobs
from kazesynth.run.planning import CLOSED_REASON
from kazesynth.store import InstanceLock, Store

from .helpers import FAKES, PowerRecorder, SchedulerRecorder, connected, failing_spec, slow_spec, start_host


async def test_requests_and_events(host: Paths, tmp_path: Path) -> None:
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)
    info = client.info
    assert info is not None
    assert info.background

    job_id = await client.add_job(failing_spec(tmp_path))
    await recorder.wait_until(lambda: State.FAILED in recorder.job_states(job_id))
    assert recorder.job_states(job_id) == [State.PENDING, State.RUNNING, State.FAILED]
    await recorder.wait_until(lambda: any(isinstance(e, QueueChanged) and e.queue.paused for e in recorder.events))
    assert not client.is_active(job_id)

    with pytest.raises(ValueError, match="is not failed or cancelled"):
        await client.retry_job(999)
    with pytest.raises(ValueError, match="is not failed or cancelled"):
        await client.continue_job(999)
    with pytest.raises(ValueError, match="The range 9-5 must have 0 <= start <= end"):
        await client.patch_job(job_id, [FrameRange(9, 5)])
    with pytest.raises(ValueError, match="its video is not encoded yet"):
        await client.patch_job(job_id, [FrameRange(5, 9)])
    await client.update_queue("default", concurrency=2, on_failure=OnFailure.CONTINUE, on_done=OnDone.PAUSED)
    await client.remove_job(job_id)

    with Store(host.database, FAKES) as store:
        assert store.get_job(job_id) is None
        queue = store.get_queue("default")
        assert queue is not None
        assert (queue.concurrency, queue.on_failure, queue.on_done) == (2, OnFailure.CONTINUE, OnDone.PAUSED)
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


async def test_connect_without_a_host(paths: Paths) -> None:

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


async def test_connect_starts_a_host(paths: Paths, worker: Path) -> None:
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


async def test_stop_ends_the_host(paths: Paths, worker: Path) -> None:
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


async def test_idle_host_waits_for_its_clients(paths: Paths, worker: Path) -> None:
    task = await start_host(paths, worker, grace=0.2, poll_interval=60)
    client = await connected(paths)
    with pytest.raises(TimeoutError):
        # Longer than the grace time: a connected client keeps the host alive.
        async with asyncio.timeout(1.0):
            await asyncio.shield(task)
    await client.close()
    async with asyncio.timeout(10):
        await task
    assert read_info(paths.daemon_file) is None


async def test_without_grace_an_idle_host_returns(paths: Paths, worker: Path) -> None:
    async with asyncio.timeout(10):
        await serve_jobs(paths, Settings(), worker, background=False, adapters=FAKES)
    assert read_info(paths.daemon_file) is None


async def test_a_running_job_keeps_the_computer_awake(host: Paths, tmp_path: Path, fake_power: PowerRecorder) -> None:
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)
    job_id = await client.add_job(failing_spec(tmp_path))
    await recorder.wait_until(lambda: State.FAILED in recorder.job_states(job_id))
    # The server calls the system before it sends the event, so the calls are done.
    assert fake_power.calls == ["hold", "release"]
    await client.close()


async def test_keep_awake_can_be_turned_off(host: Paths, tmp_path: Path, fake_power: PowerRecorder) -> None:
    Settings(keep_awake=False).save(host.settings_file)
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)
    await client.reload_settings()
    job_id = await client.add_job(failing_spec(tmp_path))
    await recorder.wait_until(lambda: State.FAILED in recorder.job_states(job_id))
    assert fake_power.calls == []
    await client.close()


def shutdown_states(recorder: SchedulerRecorder) -> list[Shutdown]:
    return [event.state for event in recorder.events if isinstance(event, ShutdownChanged)]


async def test_shutdown_when_done(paths: Paths, worker: Path, tmp_path: Path, fake_power: PowerRecorder) -> None:
    task = await start_host(paths, worker)
    recorder = SchedulerRecorder()
    client = await connected(paths, recorder)
    await client.set_shutdown_when_done(enabled=True)
    assert client.shutdown_when_done
    await client.add_job(failing_spec(tmp_path))

    # The host returns once the job is done, although a client is still connected.
    async with asyncio.timeout(10):
        await task
    assert fake_power.calls == ["hold", "release", "shutdown"]
    await client.wait_closed()
    assert shutdown_states(recorder) == [Shutdown.ARMED, Shutdown.STARTED]
    assert not client.shutdown_when_done


async def test_shutdown_waits_for_a_job(paths: Paths, worker: Path, fake_power: PowerRecorder) -> None:
    task = await start_host(paths, worker, grace=0.2)
    client = await connected(paths)
    await client.set_shutdown_when_done(enabled=True)
    await client.close()
    # Nothing ran while it was on, so the idle host exits as usual and the computer stays on.
    async with asyncio.timeout(10):
        await task
    assert fake_power.calls == []


async def test_shutdown_can_be_turned_off(
    paths: Paths, worker: Path, tmp_path: Path, fake_power: PowerRecorder
) -> None:
    task = await start_host(paths, worker, grace=0.2)
    recorder = SchedulerRecorder()
    client = await connected(paths, recorder)
    await client.set_shutdown_when_done(enabled=True)
    await client.set_shutdown_when_done(enabled=False)
    job_id = await client.add_job(failing_spec(tmp_path))
    await recorder.wait_until(lambda: State.FAILED in recorder.job_states(job_id))
    await client.close()
    async with asyncio.timeout(10):
        await task
    assert fake_power.calls == ["hold", "release"]
    assert shutdown_states(recorder) == [Shutdown.ARMED, Shutdown.OFF]


async def test_refused_shutdown_turns_it_off(
    paths: Paths, worker: Path, tmp_path: Path, fake_power: PowerRecorder
) -> None:
    fake_power.refuse = True
    task = await start_host(paths, worker)
    recorder = SchedulerRecorder()
    client = await connected(paths, recorder)
    await client.set_shutdown_when_done(enabled=True)
    await client.add_job(failing_spec(tmp_path))
    async with asyncio.timeout(10):
        await task
    await client.wait_closed()
    assert shutdown_states(recorder) == [Shutdown.ARMED, Shutdown.OFF]


async def test_shutdown_state_and_platforms(host: Paths, fake_power: PowerRecorder) -> None:
    client = await connected(host)
    await client.set_shutdown_when_done(enabled=True)

    # A client that connects later knows that the shutdown is on when connect returns.
    other = await connected(host)
    assert other.shutdown_when_done
    await other.set_shutdown_when_done(enabled=False)
    assert not other.shutdown_when_done

    fake_power.supported = False
    with pytest.raises(ValueError, match="Windows and Linux only"):
        await client.set_shutdown_when_done(enabled=True)
    assert not client.shutdown_when_done
    await client.close()
    await other.close()


@pytest.mark.parametrize("answer", [False, True], ids=["before-the-hello-reply", "before-the-ping-reply"])
async def test_a_connection_that_closes_at_once_means_no_process(paths: Paths, answer: bool) -> None:
    # Like a process that closes its clients while it exits.
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readline()
        if answer:
            writer.write(encode({"hello": {}}))
        writer.close()

    server = await asyncio.start_server(handle, HOST, 0)
    port = int(server.sockets[0].getsockname()[1])
    write_info(paths.daemon_file, ControlInfo(pid=os.getpid(), port=port, token="token"))
    client = RemoteScheduler(paths)
    async with asyncio.timeout(5):
        assert await client.connect(start=False) is None
    assert client.info is None
    server.close()
    await server.wait_closed()


async def test_a_bug_in_on_event_during_the_replay_is_raised(host: Paths) -> None:
    client = await connected(host)
    await client.set_shutdown_when_done(enabled=True)  # the replay of a new client holds the shutdown state

    def broken(_: ControlEvent) -> None:
        raise RuntimeError("bug in on_event")

    # Not "no process runs jobs": that would hide the bug.
    with pytest.raises(RuntimeError, match="bug in on_event"):
        await RemoteScheduler(host, on_event=broken).connect(start=False)
    await client.close()


def test_settings_reload_when_the_file_changes(paths: Paths, worker: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)

    def logged() -> str:
        text = caplog.text
        caplog.clear()
        return text

    with Store(paths.database, FAKES) as store:
        server = JobServer(store, Settings(), paths, worker, adapters=FAKES)
        server._check_settings()
        assert logged() == "", "no file yet: nothing changed"

        Settings(max_parallel_jobs=2).save(paths.settings_file)
        server._check_settings()
        assert server._settings.max_parallel_jobs == 2
        assert server.scheduler._settings.max_parallel_jobs == 2
        assert "settings.toml changed: reloaded" in logged()
        server._check_settings()
        assert logged() == "", "no change since the last load"

        # A broken file keeps the old settings, and the error is shown once.
        paths.settings_file.write_text("max_parallel_jobs = ", encoding="utf-8")
        server._check_settings()
        server._check_settings()
        assert logged().count("the old settings stay") == 1
        assert server._settings.max_parallel_jobs == 2

        paths.settings_file.write_bytes(b"default_python = 'D:/Vid\xe9os/python.exe'\n")  # not UTF-8
        server._check_settings()
        assert "the old settings stay" in logged()
        assert server._settings.max_parallel_jobs == 2

        # A reload request (the TUI saves) and the watcher share the version of the file.
        Settings(max_parallel_jobs=3).save(paths.settings_file)
        server._reload_settings()
        server._check_settings()
        assert logged() == ""
        assert server._settings.max_parallel_jobs == 3


async def test_the_host_watches_settings(host: Paths, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    Settings(max_parallel_jobs=2).save(host.settings_file)
    async with asyncio.timeout(10):
        # ruff: ignore[async-busy-wait] - the log has no event to wait on
        while "settings.toml changed: reloaded" not in caplog.messages:
            await asyncio.sleep(0.01)


# With VapourSynth


async def test_stop_does_not_shut_down(
    vs_python: Path, paths: Paths, worker: Path, tmp_path: Path, fake_power: PowerRecorder
) -> None:
    task = await start_host(paths, worker)
    recorder = SchedulerRecorder()
    client = await connected(paths, recorder)
    job_id = await client.add_job(slow_spec(vs_python, tmp_path / "out"))
    await recorder.wait_until(lambda: recorder.has_progress(job_id))
    await client.set_shutdown_when_done(enabled=True)
    await client.stop()
    async with asyncio.timeout(10):
        await task
    assert "shutdown" not in fake_power.calls


async def test_reload_settings_changes_keep_awake(
    vs_python: Path, host: Paths, tmp_path: Path, fake_power: PowerRecorder
) -> None:
    recorder = SchedulerRecorder()
    client = await connected(host, recorder)
    job_id = await client.add_job(slow_spec(vs_python, tmp_path / "out"))
    await recorder.wait_until(lambda: recorder.has_progress(job_id))
    assert fake_power.calls == ["hold"]

    Settings(keep_awake=False).save(host.settings_file)
    await client.reload_settings()
    assert fake_power.calls == ["hold", "release"]
    Settings().save(host.settings_file)
    await client.reload_settings()
    assert fake_power.calls == ["hold", "release", "hold"]

    await client.cancel_job(job_id)
    await recorder.wait_until(lambda: State.CANCELLED in recorder.job_states(job_id))
    assert fake_power.calls == ["hold", "release", "hold", "release"]
    await client.close()


async def test_pause_cancel_and_replay(vs_python: Path, host: Paths, tmp_path: Path) -> None:
    first = SchedulerRecorder()
    client = await connected(host, first)
    job_id = await client.add_job(slow_spec(vs_python, tmp_path / "out"))
    await first.wait_until(lambda: first.has_progress(job_id))
    assert client.is_active(job_id)
    await client.pause_job(job_id)
    assert client.is_paused(job_id)

    # A client that connects late has the state of the running job when connect returns.
    late = SchedulerRecorder()
    other = await connected(host, late)
    assert other.is_paused(job_id)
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


async def test_stop_cancels_running_jobs(vs_python: Path, paths: Paths, tmp_path: Path, worker: Path) -> None:
    task = await start_host(paths, worker)
    recorder = SchedulerRecorder()
    client = await connected(paths, recorder)
    job_id = await client.add_job(slow_spec(vs_python, tmp_path / "out"))
    await recorder.wait_until(lambda: recorder.has_progress(job_id))
    await client.stop()
    async with asyncio.timeout(10):
        await task
    with Store(paths.database, FAKES) as store:
        job = store.get_job(job_id)
        assert job is not None
        assert (job.state, job.reason) == (State.CANCELLED, CLOSED_REASON)

"""Scheduler tests: real workers and fake encoders, plus one real x264 + flac + mkvmerge run."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import ClassVar, override

import pytest

from kazesynth.adapters import ADAPTERS, Adapter, OptionValue, options_to_args
from kazesynth.config import Settings
from kazesynth.model import EncoderSettings, JobSpec, MuxSpec, OnFailure, State, TaskKind, TrackMeta, TrackSpec
from kazesynth.paths import Paths
from kazesynth.runner import Progress
from kazesynth.scheduler import (
    CLOSED_REASON,
    JobChanged,
    JobPaused,
    QueueChanged,
    Scheduler,
    SchedulerEvent,
    TaskChanged,
    TaskOutput,
    plan_tasks,
)
from kazesynth.store import Store
from kazesynth_worker.protocol import NodeInfo, OutputFormat

TESTS_DIR = Path(__file__).parent
PATTERNS = TESTS_DIR / "scripts" / "patterns.vpy"
LONG = TESTS_DIR / "scripts" / "long.vpy"
ZONES = TESTS_DIR / "scripts" / "zones.vpy"


class _Fake(Adapter):
    """Runs tests/fake_encoder.py. Job options become its command line options."""

    name: ClassVar[str] = "fake"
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


class FakeVideo(_Fake):
    name = "fake-video"


class FakeAudio(_Fake):
    name = "fake-audio"
    input_format = OutputFormat.W64


FAKES: dict[str, Adapter] = {"fake-video": FakeVideo(), "fake-audio": FakeAudio()}


class Harness:
    def __init__(self, tmp_path: Path, worker: Path, settings: Settings, adapters: Mapping[str, Adapter]) -> None:
        root = tmp_path / "home"
        self.paths = Paths(config=root / "config", data=root / "data", cache=root / "cache", logs=root / "logs")
        self.store = Store(self.paths.database, adapters)
        self.events: list[SchedulerEvent] = []
        self.wake = asyncio.Event()
        self.scheduler = Scheduler(self.store, settings, self.paths, worker, adapters=adapters, on_event=self._on_event)

    def job_states(self, job_id: int) -> list[State]:
        return [e.state for e in self.events if isinstance(e, JobChanged) and e.job_id == job_id]

    def task_runs(self, job_id: int) -> list[int]:
        """Task indexes in the order they started running."""
        return [
            e.index
            for e in self.events
            if isinstance(e, TaskChanged) and e.job_id == job_id and e.state == State.RUNNING
        ]

    def max_running_jobs(self) -> int:
        running: set[int] = set()
        peak = 0
        for event in self.events:
            if isinstance(event, JobChanged):
                if event.state == State.RUNNING:
                    running.add(event.job_id)
                else:
                    running.discard(event.job_id)
                peak = max(peak, len(running))
        return peak

    async def run(self) -> None:
        await self.scheduler.run(until_idle=True)

    def _on_event(self, event: SchedulerEvent) -> None:
        self.events.append(event)
        self.wake.set()


async def wait_until(h: Harness, condition: Callable[[], bool], seconds: float = 30.0) -> None:
    """Wait until ``condition()`` holds; scheduler events wake the wait up."""
    async with asyncio.timeout(seconds):
        while not condition():
            await h.wake.wait()
            h.wake.clear()


def _spec(
    vs_python: Path,
    out: Path,
    *,
    name: str = "job",
    script: Path = PATTERNS,
    args: dict[str, str] | None = None,
    video_options: dict[str, OptionValue] | None = None,
    video_node: int = 0,
) -> JobSpec:
    return JobSpec(
        name=name,
        script=script,
        python=vs_python,
        script_args=args or {},
        tracks=(
            TrackSpec(
                node=video_node,
                encoder=EncoderSettings("fake-video", options=video_options or {}),
                output=out / "v.bin",
            ),
            TrackSpec(node=1, encoder=EncoderSettings("fake-audio"), output=out / "a.bin"),
        ),
    )


def _slow_spec(vs_python: Path, out: Path, name: str) -> JobSpec:
    """One video track that takes a few seconds."""
    return JobSpec(
        name=name,
        script=LONG,
        python=vs_python,
        script_args={"frames": "3000"},
        tracks=(
            TrackSpec(node=0, encoder=EncoderSettings("fake-video", options={"chunk-delay": 0.01}), output=out / "v"),
        ),
    )


async def test_job_runs_audio_first_and_succeeds(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out"))
    await h.run()

    assert h.job_states(job_id) == [State.PENDING, State.RUNNING, State.DONE]
    assert [t.kind for t in h.store.tasks(job_id)] == [TaskKind.AUDIO, TaskKind.VIDEO]
    assert h.task_runs(job_id) == [0, 1]
    assert all(t.state == State.DONE for t in h.store.tasks(job_id))
    assert (tmp_path / "out" / "v.bin").exists()
    assert (tmp_path / "out" / "a.bin").exists()
    assert "fake encoder: read" in (h.paths.logs / f"job-{job_id}" / "task-1.log").read_text(encoding="utf-8")
    assert any(isinstance(e, TaskOutput) and isinstance(e.event, Progress) for e in h.events)


async def test_failure_stops_the_queue(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    marker = tmp_path / "fail"
    marker.touch()
    h = Harness(tmp_path, worker, Settings(on_failure=OnFailure.STOP), FAKES)
    failing = h.scheduler.add_job(_spec(vs_python, tmp_path / "1", video_options={"fail-if-exists": str(marker)}))
    waiting = h.scheduler.add_job(_spec(vs_python, tmp_path / "2"))
    await h.run()

    assert h.job_states(failing)[-1] == State.FAILED
    assert h.job_states(waiting) == [State.PENDING]
    queue = h.store.get_queue("default")
    assert queue is not None
    assert queue.paused
    assert any(isinstance(e, QueueChanged) and e.queue.paused for e in h.events)


async def test_failure_continues_when_set(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    marker = tmp_path / "fail"
    marker.touch()
    h = Harness(tmp_path, worker, Settings(on_failure=OnFailure.CONTINUE), FAKES)
    failing = h.scheduler.add_job(_spec(vs_python, tmp_path / "1", video_options={"fail-if-exists": str(marker)}))
    second = h.scheduler.add_job(_spec(vs_python, tmp_path / "2"))
    await h.run()

    assert h.job_states(failing)[-1] == State.FAILED
    assert h.job_states(second)[-1] == State.DONE


async def test_retry_skips_done_tasks(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    marker = tmp_path / "fail"
    marker.touch()
    h = Harness(tmp_path, worker, Settings(on_failure=OnFailure.CONTINUE), FAKES)
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out", video_options={"fail-if-exists": str(marker)}))
    await h.run()
    assert [t.state for t in h.store.tasks(job_id)] == [State.DONE, State.FAILED]

    marker.unlink()
    h.events.clear()
    h.scheduler.retry_job(job_id)
    await h.run()

    assert h.task_runs(job_id) == [1], "the done audio task is skipped"
    assert h.job_states(job_id)[-1] == State.DONE


async def test_unknown_node_fails_with_a_clear_reason(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(on_failure=OnFailure.CONTINUE), FAKES)
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out", video_node=7))
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.FAILED
    assert job.reason is not None
    assert "Output 7 does not exist" in job.reason


async def test_last_node_is_the_last_output_of_the_tool_kind(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    # zones.vpy: 0 = video (100 frames), 1 = audio, 2 = video (10 frames).
    h = Harness(tmp_path, worker, Settings(), FAKES)
    out = tmp_path / "out"
    spec = JobSpec(
        name="job",
        script=ZONES,
        python=vs_python,
        tracks=(
            TrackSpec(node="last", encoder=EncoderSettings("fake-video"), output=out / "v.bin"),
            TrackSpec(node="last", encoder=EncoderSettings("fake-audio"), output=out / "a.bin"),
        ),
    )
    job_id = h.scheduler.add_job(spec)
    await h.run()

    assert h.job_states(job_id)[-1] == State.DONE
    frame = 64 * 48 * 3 // 2
    assert 10 * frame < int((out / "v.bin").read_text(encoding="utf-8")) < 11 * frame, "output 2, not output 0"
    assert (out / "a.bin").exists()


async def test_attachment_pattern_without_files_fails_the_mux(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    # mkvmerge is never started: any existing file will do.
    h = Harness(tmp_path, worker, Settings(tools={"mkvmerge": sys.executable}), FAKES)
    out = tmp_path / "out"
    fonts = tmp_path / "fonts" / "*.ttf"
    spec = _spec(vs_python, out)._replace(mux=MuxSpec(output=out / "job.mkv", attachments=(fonts,)))
    job_id = h.scheduler.add_job(spec)
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.FAILED
    assert job.reason is not None
    assert f"no attachment file found for {fonts}" in job.reason
    assert [t.state for t in h.store.tasks(job_id)] == [State.DONE, State.DONE, State.FAILED]


# Short jobs are enough for the two tests below: the scheduler starts every allowed job
# in one pass, and each job reports "running" before it can finish.


async def test_queue_concurrency(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    h.store.ensure_queue("default", on_failure=OnFailure.STOP, concurrency=2)
    for number in range(2):
        h.scheduler.add_job(_spec(vs_python, tmp_path / str(number), name=f"job{number}"))
    await h.run()
    assert h.max_running_jobs() == 2


async def test_global_limit_across_queues(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(max_parallel_jobs=1), FAKES)
    h.scheduler.add_job(_spec(vs_python, tmp_path / "a", name="a"), queue="one")
    h.scheduler.add_job(_spec(vs_python, tmp_path / "b", name="b"), queue="two")
    await h.run()
    assert h.max_running_jobs() == 1


async def test_cancel_running_job_does_not_stop_queue(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(on_failure=OnFailure.STOP), FAKES)
    job_id = h.scheduler.add_job(_slow_spec(vs_python, tmp_path / "a", "a"))
    second = h.scheduler.add_job(_spec(vs_python, tmp_path / "b"))

    runner = asyncio.create_task(h.scheduler.run(until_idle=True))
    await wait_until(h, lambda: any(isinstance(e, TaskOutput) and isinstance(e.event, Progress) for e in h.events))
    await h.scheduler.cancel_job(job_id)
    await runner

    assert h.job_states(job_id)[-1] == State.CANCELLED
    assert h.job_states(second)[-1] == State.DONE


async def test_pause_and_resume_job(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    job_id = h.scheduler.add_job(_slow_spec(vs_python, tmp_path / "a", "a"))

    def last_frame() -> int:
        frames = [e.event.frame for e in h.events if isinstance(e, TaskOutput) and isinstance(e.event, Progress)]
        return frames[-1] if frames else 0

    runner = asyncio.create_task(h.scheduler.run(until_idle=True))
    await wait_until(h, lambda: last_frame() >= 100)
    await h.scheduler.pause_job(job_id)
    await asyncio.sleep(0.5)  # longer than the worker's progress interval (0.25 s)
    paused_at = last_frame()
    await asyncio.sleep(0.5)
    still_at = last_frame()
    await h.scheduler.resume_job(job_id)
    await runner

    assert paused_at == still_at
    assert h.job_states(job_id)[-1] == State.DONE
    assert [e for e in h.events if isinstance(e, JobPaused)] == [JobPaused(job_id, True), JobPaused(job_id, False)]


async def test_keep_alive_holds_an_idle_scheduler(worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    scheduler = Scheduler(h.store, Settings(), h.paths, worker, adapters=FAKES, poll_interval=0.01)
    checks = 0

    def keep_alive() -> bool:
        nonlocal checks
        checks += 1
        return checks < 5

    async with asyncio.timeout(10):
        await scheduler.run(until_idle=True, keep_alive=keep_alive)
    assert checks == 5, "an idle scheduler returns only when keep_alive() is False"


@pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("x264", "flac", "mkvmerge")), reason="needs x264, flac and mkvmerge"
)
async def test_real_encode_and_mux(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    chapters = tmp_path / "chapters.txt"
    chapters.write_text("CHAPTER01=00:00:00.000\nCHAPTER01NAME=Intro\n", encoding="utf-8")
    (tmp_path / "fonts").mkdir()
    for name in ("Main.ttf", "Signs.ttf"):
        (tmp_path / "fonts" / name).write_bytes(b"not a real font")
    spec = JobSpec(
        name="real",
        script=PATTERNS,
        python=vs_python,
        script_args={"width": "64", "height": "48", "frames": "5"},
        tracks=(
            TrackSpec(
                node=0,
                encoder=EncoderSettings("x264", options={"preset": "ultrafast"}),
                output=out / "v.264",
                meta=TrackMeta(language="jpn", name="Video"),
            ),
            TrackSpec(node=1, encoder=EncoderSettings("flac"), output=out / "a.flac", meta=TrackMeta(language="jpn")),
        ),
        mux=MuxSpec(
            output=out / "real.mkv",
            title="Real",
            keep_intermediates=False,
            chapters=chapters,
            attachments=(tmp_path / "fonts" / "*.ttf",),
        ),
    )
    h = Harness(tmp_path, worker, Settings(), ADAPTERS)
    job_id = h.scheduler.add_job(spec)
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.DONE, job.reason
    assert not (out / "v.264").exists(), "intermediates are deleted after the mux"
    assert not (out / "a.flac").exists()

    mkvmerge = shutil.which("mkvmerge")
    assert mkvmerge is not None
    probe = await asyncio.to_thread(
        subprocess.run, [mkvmerge, "-J", str(out / "real.mkv")], capture_output=True, check=True
    )
    info = json.loads(probe.stdout)
    assert info["container"]["properties"]["title"] == "Real"
    tracks = info["tracks"]
    assert [t["type"] for t in tracks] == ["video", "audio"]
    assert tracks[0]["properties"]["language"] == "jpn"
    assert tracks[0]["properties"]["track_name"] == "Video"
    assert tracks[0]["properties"]["default_duration"] == 41708333
    assert [a["file_name"] for a in info["attachments"]] == ["Main.ttf", "Signs.ttf"]
    assert info["chapters"] == [{"num_entries": 1}]


async def test_replace_job(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    h.store.ensure_queue("hold", on_failure=OnFailure.STOP)
    h.store.update_queue("hold", paused=True)
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "a"), queue="hold")

    new_spec = _slow_spec(vs_python, tmp_path / "b", "replaced")
    h.scheduler.replace_job(job_id, new_spec, "default")
    job = h.store.get_job(job_id)
    assert job is not None
    assert (job.spec, job.queue) == (new_spec, "default")
    assert [t.kind for t in h.store.tasks(job_id)] == [TaskKind.VIDEO]

    runner = asyncio.create_task(h.scheduler.run(until_idle=True))
    await wait_until(h, lambda: h.scheduler.is_active(job_id))
    with pytest.raises(ValueError, match="running"):
        h.scheduler.replace_job(job_id, new_spec, "default")
    await h.scheduler.cancel_job(job_id)
    await runner


async def test_resume_after_crash_skips_done_tasks(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    out = tmp_path / "out"
    job_id = h.scheduler.add_job(_spec(vs_python, out))
    # What a crash during the video task leaves behind: audio done, job and video task running.
    out.mkdir()
    (out / "a.bin").write_text("done before the crash")
    h.store.set_task_state(job_id, 0, State.DONE)
    h.store.set_task_state(job_id, 1, State.RUNNING)
    h.store.set_job_state(job_id, State.RUNNING)

    await h.run()
    assert h.job_states(job_id)[-1] == State.DONE
    assert h.task_runs(job_id) == [1], "only the interrupted task runs again"
    assert (out / "a.bin").read_text() == "done before the crash"


async def test_stopping_the_scheduler_records_the_interrupted_task(
    vs_python: Path, worker: Path, tmp_path: Path
) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    job_id = h.scheduler.add_job(_slow_spec(vs_python, tmp_path / "a", "a"))

    runner = asyncio.create_task(h.scheduler.run())
    await wait_until(h, lambda: any(isinstance(e, TaskOutput) and isinstance(e.event, Progress) for e in h.events))
    runner.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await runner

    job = h.store.get_job(job_id)
    assert job is not None
    assert (job.state, job.reason) == (State.CANCELLED, CLOSED_REASON)
    task = h.store.tasks(job_id)[0]
    assert (task.state, task.reason) == (State.CANCELLED, CLOSED_REASON)
    log = (h.paths.logs / f"job-{job_id}" / "task-0.log").read_text(encoding="utf-8")
    assert log.startswith("=== started ")
    assert f"=== cancelled: {CLOSED_REASON}" in log
    queue = h.store.get_queue("default")
    assert queue is not None
    assert not queue.paused, "a cancelled job never stops its queue"


async def test_jobs_added_by_another_process_are_picked_up(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    scheduler = Scheduler(h.store, Settings(), h.paths, worker, adapters=FAKES, poll_interval=0.2)
    other = Store(h.paths.database, FAKES)  # like `kaze add` in another terminal

    runner = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.5)
    spec = _spec(vs_python, tmp_path / "out")
    other.ensure_queue("default", on_failure=OnFailure.STOP)
    job_id = other.add_job("default", spec, [(t.kind, t.label) for t in plan_tasks(spec, FAKES)])
    for _ in range(300):
        job = h.store.get_job(job_id)
        if job is not None and job.state == State.DONE:
            break
        await asyncio.sleep(0.1)
    runner.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await runner

    other.close()
    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.DONE


async def test_remove_job_deletes_its_logs(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out"))
    await h.run()
    logs = h.paths.logs / f"job-{job_id}"
    assert logs.is_dir()
    h.scheduler.remove_job(job_id)
    assert not logs.exists()
    assert h.store.get_job(job_id) is None
    assert (tmp_path / "out" / "v.bin").exists(), "encoded files are kept"


async def test_output_folder_error_fails_the_task_with_a_clear_reason(
    vs_python: Path, worker: Path, tmp_path: Path
) -> None:
    h = Harness(tmp_path, worker, Settings(), FAKES)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    job_id = h.scheduler.add_job(_spec(vs_python, blocker / "out"))
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.FAILED
    assert job.reason is not None
    assert "Unexpected error" not in job.reason
    assert [task.state for task in h.store.tasks(job_id)] == [State.FAILED, State.PENDING]


class BrokenVideo(_Fake):
    name = "broken-video"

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
        raise RuntimeError("bug in an adapter")


async def test_unexpected_error_does_not_leave_the_task_running(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    h = Harness(tmp_path, worker, Settings(), {**FAKES, "broken-video": BrokenVideo()})
    spec = JobSpec(
        name="broken",
        script=PATTERNS,
        python=vs_python,
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("broken-video"), output=tmp_path / "v.bin"),),
    )
    job_id = h.scheduler.add_job(spec)
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.FAILED
    task = h.store.tasks(job_id)[0]
    assert task.state == State.FAILED
    assert task.reason is not None
    assert "bug in an adapter" in task.reason

"""Scheduler tests: real workers and fake encoders, plus one real x264 + flac + mkvmerge run."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import override

import pytest

from kazesynth.adapters import ADAPTERS, Adapter, OptionValue
from kazesynth.config.settings import Settings
from kazesynth.core.annexb import Codec, scan
from kazesynth.core.events import JobPaused, Progress, QueueChanged, TaskOutput
from kazesynth.core.model import (
    EncoderSettings,
    FrameRange,
    JobSpec,
    MuxSpec,
    OnDone,
    OnFailure,
    State,
    TaskKind,
    TrackMeta,
    TrackSpec,
)
from kazesynth.core.paths import Paths
from kazesynth.run.planning import CLOSED_REASON, plan_tasks
from kazesynth.run.scheduler import Scheduler
from kazesynth.store import CONTINUE_REASON, Store
from kazesynth_worker.protocol import NodeInfo

from .helpers import FAKES, LONG, PATTERNS, ZONES, FakeAdapter, SchedulerRecorder, payloads, slow_spec


class Harness(SchedulerRecorder):
    """A scheduler with its own store, which records the events of the scheduler."""

    def __init__(self, paths: Paths, worker: Path, settings: Settings, adapters: Mapping[str, Adapter] = FAKES) -> None:
        super().__init__()
        self.paths = paths
        self.store = Store(paths.database, adapters)
        self.scheduler = Scheduler(self.store, settings, paths, worker, adapters=adapters, on_event=self)

    async def run(self) -> None:
        await self.scheduler.run(until_idle=True)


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


async def test_job_runs_audio_first_and_succeeds(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out"))
    await h.run()

    assert h.job_states(job_id) == [State.PENDING, State.RUNNING, State.DONE]
    assert [t.kind for t in h.store.tasks(job_id)] == [TaskKind.AUDIO, TaskKind.VIDEO]
    assert h.task_runs(job_id) == [0, 1]
    assert all(t.state == State.DONE for t in h.store.tasks(job_id))
    assert (tmp_path / "out" / "v.bin").exists()
    assert (tmp_path / "out" / "a.bin").exists()
    assert "fake encoder: read" in (h.paths.logs / f"job-{job_id}" / "task-1.log").read_text(encoding="utf-8")
    assert h.has_progress(job_id)


async def test_failure_stops_the_queue(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    marker = tmp_path / "fail"
    marker.touch()
    h = Harness(paths, worker, Settings(on_failure=OnFailure.STOP))
    failing = h.scheduler.add_job(_spec(vs_python, tmp_path / "1", video_options={"fail-if-exists": str(marker)}))
    waiting = h.scheduler.add_job(_spec(vs_python, tmp_path / "2"))
    await h.run()

    assert h.job_states(failing)[-1] == State.FAILED
    assert h.job_states(waiting) == [State.PENDING]
    queue = h.store.get_queue("default")
    assert queue is not None
    assert queue.paused
    assert any(isinstance(e, QueueChanged) and e.queue.paused for e in h.events)


async def test_failure_continues_when_set(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    marker = tmp_path / "fail"
    marker.touch()
    h = Harness(paths, worker, Settings(on_failure=OnFailure.CONTINUE))
    failing = h.scheduler.add_job(_spec(vs_python, tmp_path / "1", video_options={"fail-if-exists": str(marker)}))
    second = h.scheduler.add_job(_spec(vs_python, tmp_path / "2"))
    await h.run()

    assert h.job_states(failing)[-1] == State.FAILED
    assert h.job_states(second)[-1] == State.DONE


async def test_queue_pauses_after_its_last_job_when_set(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings(on_done=OnDone.PAUSED))
    first = h.scheduler.add_job(_spec(vs_python, tmp_path / "1"))
    second = h.scheduler.add_job(_spec(vs_python, tmp_path / "2"))
    await h.run()

    assert h.job_states(first)[-1] == State.DONE
    assert h.job_states(second)[-1] == State.DONE
    assert [e.queue.paused for e in h.events if isinstance(e, QueueChanged)] == [True], (
        "the queue pauses once, after its last job"
    )

    later = h.scheduler.add_job(_spec(vs_python, tmp_path / "3"))
    await h.run()
    assert h.job_states(later) == [State.PENDING], "a job added later waits until the queue resumes"


async def test_retry_skips_done_tasks(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    marker = tmp_path / "fail"
    marker.touch()
    h = Harness(paths, worker, Settings(on_failure=OnFailure.CONTINUE))
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out", video_options={"fail-if-exists": str(marker)}))
    await h.run()
    assert [t.state for t in h.store.tasks(job_id)] == [State.DONE, State.FAILED]

    marker.unlink()
    h.events.clear()
    h.scheduler.retry_job(job_id)
    await h.run()

    assert h.task_runs(job_id) == [1], "the done audio task is skipped"
    assert h.job_states(job_id)[-1] == State.DONE


async def test_unknown_node_fails_with_a_clear_reason(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings(on_failure=OnFailure.CONTINUE))
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out", video_node=7))
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.FAILED
    assert job.reason is not None
    assert "Output 7 does not exist" in job.reason


async def test_last_node_is_the_last_output_of_the_tool_kind(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    # zones.vpy: 0 = video (100 frames), 1 = audio, 2 = video (10 frames).
    h = Harness(paths, worker, Settings())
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


async def test_attachment_pattern_without_files_fails_the_mux(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    # mkvmerge is never started: any existing file will do.
    h = Harness(paths, worker, Settings(tools={"mkvmerge": sys.executable}))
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


@pytest.mark.skipif(not shutil.which("mkvmerge"), reason="needs mkvmerge")
async def test_failed_mux_leaves_no_mkv(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    # mkvmerge cannot read the fake track files, so the mux fails.
    h = Harness(paths, worker, Settings())
    out = tmp_path / "out"
    out.mkdir()
    stale = out / "job.mkv.muxing"
    stale.write_bytes(b"left by a crash")
    job_id = h.scheduler.add_job(_spec(vs_python, out / "raw")._replace(mux=MuxSpec(output=out / "job.mkv")))
    await h.run()

    assert [t.state for t in h.store.tasks(job_id)] == [State.DONE, State.DONE, State.FAILED]
    assert sorted(path.name for path in out.iterdir()) == ["raw"], "no MKV and no temporary file"


# Short jobs are enough for the two tests below: the scheduler starts every allowed job
# in one pass, and each job reports "running" before it can finish.


async def test_queue_concurrency(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
    h.store.ensure_queue("default", on_failure=OnFailure.STOP, concurrency=2)
    for number in range(2):
        h.scheduler.add_job(_spec(vs_python, tmp_path / str(number), name=f"job{number}"))
    await h.run()
    assert h.max_running_jobs() == 2


async def test_global_limit_across_queues(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings(max_parallel_jobs=1))
    h.scheduler.add_job(_spec(vs_python, tmp_path / "a", name="a"), queue="one")
    h.scheduler.add_job(_spec(vs_python, tmp_path / "b", name="b"), queue="two")
    await h.run()
    assert h.max_running_jobs() == 1


async def test_cancel_running_job_does_not_stop_queue(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings(on_failure=OnFailure.STOP))
    job_id = h.scheduler.add_job(slow_spec(vs_python, tmp_path / "a", "a"))
    second = h.scheduler.add_job(_spec(vs_python, tmp_path / "b"))

    runner = asyncio.create_task(h.scheduler.run(until_idle=True))
    await h.wait_until(lambda: h.has_progress(job_id))
    await h.scheduler.cancel_job(job_id)
    await runner

    assert h.job_states(job_id)[-1] == State.CANCELLED
    assert h.job_states(second)[-1] == State.DONE


async def test_pause_and_resume_job(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
    job_id = h.scheduler.add_job(slow_spec(vs_python, tmp_path / "a", "a", frames=1500))

    def last_frame() -> int:
        frames = [e.event.frame for e in h.events if isinstance(e, TaskOutput) and isinstance(e.event, Progress)]
        return frames[-1] if frames else 0

    runner = asyncio.create_task(h.scheduler.run(until_idle=True))
    await h.wait_until(lambda: last_frame() >= 100)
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


def _annexb_spec(vs_python: Path, out: Path, frames: int) -> JobSpec:
    """One video track that writes a fake H.264 stream, with an IDR every 50 frames."""
    options: dict[str, OptionValue] = {"annexb-keyint": 50, "chunk-delay": 0.005}
    return JobSpec(
        name="annexb",
        script=LONG,
        python=vs_python,
        script_args={"frames": str(frames)},
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video", options=options), output=out / "v.264"),),
    )


async def test_continue_encodes_only_the_rest(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
    out = tmp_path / "out"
    job_id = h.scheduler.add_job(_annexb_spec(vs_python, out, 300))
    runner = asyncio.create_task(h.scheduler.run(until_idle=True))
    await h.wait_until(lambda: any(frame >= 100 for frame in h.frames(job_id)))
    await h.scheduler.cancel_job(job_id)
    await runner
    assert h.job_states(job_id)[-1] == State.CANCELLED
    stopped = scan(out / "v.264", Codec.H264)
    assert stopped.cut is not None
    start = stopped.cut.frame

    h.events.clear()
    h.scheduler.continue_job(job_id)
    task = h.store.tasks(job_id)[0]
    assert (task.state, task.reason) == (State.CANCELLED, CONTINUE_REASON)
    await h.run()

    assert h.job_states(job_id)[-1] == State.DONE
    log = (paths.logs / f"job-{job_id}" / "task-0.log").read_text(encoding="utf-8")
    assert f"=== continue: frame {start} of 300, into v.part1.264" in log
    frames = h.frames(job_id)
    assert frames[0] >= start, "progress counts from frame 0 of the clip"
    assert frames[-1] == 300
    # The first run wrote frames 0 to start - 1. The continue wrote the rest, numbered from 0.
    assert payloads((out / "v.264").read_bytes()) == [*range(start), *range(300 - start)]
    assert sorted(path.name for path in out.iterdir()) == ["v.264"]


async def test_a_new_encode_deletes_the_parts_of_an_older_one(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "v.part1.bin").write_bytes(b"left by a continue that was retried")
    h = Harness(paths, worker, Settings())
    job_id = h.scheduler.add_job(_spec(vs_python, out))
    await h.run()

    assert h.job_states(job_id)[-1] == State.DONE
    assert not (out / "v.part1.bin").exists()
    log = (paths.logs / f"job-{job_id}" / "task-1.log").read_text(encoding="utf-8")
    assert "=== continue" not in log


def test_continue_checks_the_job_and_its_stopped_video_tasks(worker: Path, paths: Paths, tmp_path: Path) -> None:
    class NoStreamVideo(FakeAdapter):
        name = "fake-video"

    h = Harness(paths, worker, Settings(), {**FAKES, "fake-video": NoStreamVideo()})
    job_id = h.scheduler.add_job(_spec(tmp_path / "python", tmp_path / "out"))
    with pytest.raises(ValueError, match="is not failed or cancelled"):
        h.scheduler.continue_job(job_id)

    # The audio task never continues, so its encoder is not checked.
    h.store.set_job_state(job_id, State.CANCELLED)
    h.store.set_task_state(job_id, 0, State.CANCELLED)
    h.scheduler.continue_job(job_id)
    assert [t.state for t in h.store.tasks(job_id)] == [State.PENDING, State.PENDING]

    h.store.set_job_state(job_id, State.CANCELLED)
    h.store.set_task_state(job_id, 1, State.CANCELLED)
    with pytest.raises(ValueError, match=r"cannot continue: fake-video encodes cannot continue\. Retry it instead"):
        h.scheduler.continue_job(job_id)


def _patch_spec(vs_python: Path, out: Path, video_options: dict[str, OptionValue] | None = None) -> JobSpec:
    """100 frames: a fake H.264 stream with an IDR every 10 frames, and audio."""
    options: dict[str, OptionValue] = {"annexb-keyint": 10, **(video_options or {})}
    return JobSpec(
        name="patch",
        script=PATTERNS,
        python=vs_python,
        script_args={"width": "64", "height": "48", "frames": "100"},
        tracks=(
            TrackSpec(node=0, encoder=EncoderSettings("fake-video", options=options), output=out / "v.264"),
            TrackSpec(node=1, encoder=EncoderSettings("fake-audio"), output=out / "a.bin"),
        ),
    )


async def test_patch_encodes_only_the_ranges_again(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
    out = tmp_path / "out"
    job_id = h.scheduler.add_job(_patch_spec(vs_python, out))
    await h.run()
    assert h.job_states(job_id)[-1] == State.DONE
    (out / "a.bin").write_text("done before the patch")

    h.events.clear()
    h.scheduler.patch_job(job_id, [FrameRange(15, 25), FrameRange(70, 70)])
    video = h.store.tasks(job_id)[1]
    assert (video.state, video.reason) == (State.PENDING, "Patches frames 15-25, 70")
    await h.run()

    assert h.job_states(job_id)[-1] == State.DONE
    assert h.task_runs(job_id) == [1], "done audio is kept"
    assert (out / "a.bin").read_text() == "done before the patch"
    # The fake encoder numbers the frames of each piece from 0.
    pieces = [*range(10), *range(20), *range(30, 70), *range(10), *range(80, 100)]
    assert payloads((out / "v.264").read_bytes()) == pieces
    assert sorted(path.name for path in out.iterdir()) == ["a.bin", "v.264"]
    assert h.store.tasks(job_id)[1].patch == ()
    assert h.frames(job_id)[-1] == 30, "progress counts the frames of all the pieces"

    log = (paths.logs / f"job-{job_id}" / "task-1.log").read_text(encoding="utf-8")
    assert "=== patch: frames 15-25, 70 grow to the IDR frames around them: 10-29, 70-79 (30 of 100 frames)" in log
    assert "=== patch: piece 2/2, frames 70-79, into v.patch2.264" in log


async def test_a_failed_patch_keeps_the_video_and_runs_again_on_retry(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings(on_failure=OnFailure.CONTINUE))
    out = tmp_path / "out"
    marker = tmp_path / "fail"
    job_id = h.scheduler.add_job(_patch_spec(vs_python, out, {"fail-if-exists": str(marker)}))
    await h.run()
    encoded = (out / "v.264").read_bytes()

    marker.touch()
    h.scheduler.patch_job(job_id, [FrameRange(42, 42)])
    await h.run()
    assert h.job_states(job_id)[-1] == State.FAILED
    assert (out / "v.264").read_bytes() == encoded, "the video changes only when every piece is done"
    assert h.store.tasks(job_id)[1].patch == (FrameRange(42, 42),)

    marker.unlink()
    h.scheduler.retry_job(job_id)
    await h.run()
    assert h.job_states(job_id)[-1] == State.DONE
    assert payloads((out / "v.264").read_bytes()) == [*range(40), *range(10), *range(50, 100)]


def test_patch_job_checks_the_job(worker: Path, paths: Paths, tmp_path: Path) -> None:
    class NoStreamVideo(FakeAdapter):
        name = "fake-video"

    out = tmp_path / "out"
    h = Harness(paths, worker, Settings())
    job_id = h.scheduler.add_job(_patch_spec(tmp_path / "python", out))
    with pytest.raises(ValueError, match="Give at least one frame range"):
        h.scheduler.patch_job(job_id, [])
    with pytest.raises(ValueError, match="is not done, failed or cancelled"):
        h.scheduler.patch_job(job_id, [FrameRange(5, 5)])

    h.store.set_job_state(job_id, State.FAILED)
    h.store.set_task_state(job_id, 0, State.DONE)
    h.store.set_task_state(job_id, 1, State.FAILED)
    with pytest.raises(ValueError, match=r"its video is not encoded yet\. Retry or continue it"):
        h.scheduler.patch_job(job_id, [FrameRange(5, 5)])

    h.store.set_task_state(job_id, 1, State.DONE)
    with pytest.raises(ValueError, match=r"v\.264 does not exist\. The mux deletes it when keep_intermediates"):
        h.scheduler.patch_job(job_id, [FrameRange(5, 5)])

    out.mkdir()
    (out / "v.264").write_bytes(b"")
    no_stream = Harness(paths, worker, Settings(), {**FAKES, "fake-video": NoStreamVideo()})
    with pytest.raises(ValueError, match="cannot be patched: fake-video encodes cannot continue"):
        no_stream.scheduler.patch_job(job_id, [FrameRange(5, 5)])

    h.scheduler.patch_job(job_id, [FrameRange(5, 5)])
    assert [t.state for t in h.store.tasks(job_id)] == [State.DONE, State.PENDING]


async def test_keep_alive_holds_an_idle_scheduler(worker: Path, paths: Paths) -> None:
    h = Harness(paths, worker, Settings())
    # Longer than the timeout below: the scheduler checks again when keep_alive() says, not at the next poll.
    scheduler = Scheduler(h.store, Settings(), h.paths, worker, adapters=FAKES, poll_interval=60)
    checks = 0

    def keep_alive() -> float:
        nonlocal checks
        checks += 1
        return 0.01 if checks < 5 else 0.0

    async with asyncio.timeout(10):
        await scheduler.run(until_idle=True, keep_alive=keep_alive)
    assert checks == 5, "an idle scheduler returns only when keep_alive() is 0"


@pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("x264", "flac", "mkvmerge")), reason="needs x264, flac and mkvmerge"
)
async def test_real_encode_and_mux(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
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
                output=out / "raw" / "v.264",
                meta=TrackMeta(language="jpn", name="Video"),
            ),
            TrackSpec(
                node=1, encoder=EncoderSettings("flac"), output=out / "raw" / "a.flac", meta=TrackMeta(language="jpn")
            ),
        ),
        mux=MuxSpec(
            output=out / "real.mkv",
            title="Real",
            keep_intermediates=False,
            chapters=chapters,
            attachments=(tmp_path / "fonts" / "*.ttf",),
        ),
    )
    h = Harness(paths, worker, Settings(), ADAPTERS)
    job_id = h.scheduler.add_job(spec)
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.DONE, job.reason
    assert [path.name for path in out.iterdir()] == ["real.mkv"], (
        "the track files and their empty folder are deleted after the mux, and no temporary file is left"
    )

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


@pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("x264", "flac", "mkvmerge")), reason="needs x264, flac and mkvmerge"
)
async def test_real_patch_and_mux(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    out = tmp_path / "out"
    video = EncoderSettings("x264", options={"preset": "ultrafast", "keyint": "20"}, extra_args=("--scenecut", "0"))
    spec = JobSpec(
        name="real",
        script=PATTERNS,
        python=vs_python,
        script_args={"width": "64", "height": "48", "frames": "60"},
        tracks=(
            TrackSpec(node=0, encoder=video, output=out / "v.264"),
            TrackSpec(node=1, encoder=EncoderSettings("flac"), output=out / "a.flac"),
        ),
        mux=MuxSpec(output=out / "real.mkv"),
    )
    h = Harness(paths, worker, Settings(), ADAPTERS)
    job_id = h.scheduler.add_job(spec)
    await h.run()
    assert h.job_states(job_id)[-1] == State.DONE

    (out / "real.mkv").unlink()
    h.events.clear()
    h.scheduler.patch_job(job_id, [FrameRange(25, 30)])
    await h.run()

    job = h.store.get_job(job_id)
    assert job is not None
    assert job.state == State.DONE, job.reason
    assert h.task_runs(job_id) == [1, 2], "the video and the mux run again, not the audio"
    log = (paths.logs / f"job-{job_id}" / "task-1.log").read_text(encoding="utf-8")
    assert "grow to the IDR frames around them: 20-39 (20 of 60 frames)" in log
    patched = scan(out / "v.264", Codec.H264)
    assert (patched.frames, tuple(cut.frame for cut in patched.cuts)) == (60, (20, 40))
    assert (out / "real.mkv").exists()


async def test_replace_job(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
    h.store.ensure_queue("hold", on_failure=OnFailure.STOP)
    h.store.update_queue("hold", paused=True)
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "a"), queue="hold")

    new_spec = slow_spec(vs_python, tmp_path / "b", "replaced")
    h.scheduler.replace_job(job_id, new_spec, "default")
    job = h.store.get_job(job_id)
    assert job is not None
    assert (job.spec, job.queue) == (new_spec, "default")
    assert [t.kind for t in h.store.tasks(job_id)] == [TaskKind.VIDEO]

    runner = asyncio.create_task(h.scheduler.run(until_idle=True))
    await h.wait_until(lambda: h.scheduler.is_active(job_id))
    with pytest.raises(ValueError, match="running"):
        h.scheduler.replace_job(job_id, new_spec, "default")
    await h.scheduler.cancel_job(job_id)
    await runner


async def test_resume_after_crash_skips_done_tasks(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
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
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings())
    job_id = h.scheduler.add_job(slow_spec(vs_python, tmp_path / "a", "a"))

    runner = asyncio.create_task(h.scheduler.run())
    await h.wait_until(lambda: h.has_progress(job_id))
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


async def test_jobs_added_by_another_process_are_picked_up(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings())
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


async def test_remove_job_deletes_its_logs(vs_python: Path, worker: Path, paths: Paths, tmp_path: Path) -> None:
    h = Harness(paths, worker, Settings())
    job_id = h.scheduler.add_job(_spec(vs_python, tmp_path / "out"))
    await h.run()
    logs = h.paths.logs / f"job-{job_id}"
    assert logs.is_dir()
    h.scheduler.remove_job(job_id)
    assert not logs.exists()
    assert h.store.get_job(job_id) is None
    assert (tmp_path / "out" / "v.bin").exists(), "encoded files are kept"


async def test_output_folder_error_fails_the_task_with_a_clear_reason(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings())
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


class BrokenVideo(FakeAdapter):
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


async def test_unexpected_error_does_not_leave_the_task_running(
    vs_python: Path, worker: Path, paths: Paths, tmp_path: Path
) -> None:
    h = Harness(paths, worker, Settings(), {**FAKES, "broken-video": BrokenVideo()})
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

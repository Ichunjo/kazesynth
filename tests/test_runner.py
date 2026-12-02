"""Runner tests: a real worker piped into a fake encoder."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from kazesynth.adapters import Adapter, OptionValue
from kazesynth.runner import EncodeRun, EncodeSpec, LogLine, MuxRun, Progress, RunEvent, Status
from kazesynth_worker.protocol import ExitCode, NodeInfo, OutputFormat, VideoNodeInfo

TESTS_DIR = Path(__file__).parent
LONG_SCRIPT = TESTS_DIR / "scripts" / "long.vpy"
FRAME_BYTES = len(b"FRAME\n") + 64 * 48 * 3 // 2


class FakeEncoder(Adapter):
    name = "fake"
    input_format = OutputFormat.Y4M
    default_binary = sys.executable

    def __init__(self, chunk_delay: float = 0.0, fail_after: int | None = None) -> None:
        self.chunk_delay = chunk_delay
        self.fail_after = fail_after

    def build_args(
        self,
        binary: str,
        output: Path,
        node: NodeInfo,
        *,
        options: Mapping[str, OptionValue],
        extra_args: Sequence[str],
    ) -> list[str]:
        args = [binary, str(TESTS_DIR / "fake_encoder.py"), "--output", str(output)]
        args += ["--chunk-delay", str(self.chunk_delay)]
        if self.fail_after is not None:
            args += ["--fail-after", str(self.fail_after)]
        return args


class Recorder:
    def __init__(self) -> None:
        self.events: list[RunEvent] = []
        self.wake = asyncio.Event()

    @property
    def last_frame(self) -> int:
        progress = [e.frame for e in self.events if isinstance(e, Progress)]
        return progress[-1] if progress else 0

    def __call__(self, event: RunEvent) -> None:
        self.events.append(event)
        self.wake.set()

    def logs(self, source: str) -> str:
        return "\n".join(e.text for e in self.events if isinstance(e, LogLine) and e.source == source)


def _spec(
    vs_python: Path,
    worker: Path,
    output: Path,
    adapter: FakeEncoder,
    frames: int,
    *,
    expected: int | None = None,
    args: dict[str, str] | None = None,
) -> EncodeSpec:
    node = VideoNodeInfo(
        index=0,
        kind="video",
        width=64,
        height=48,
        format="YUV420P8",
        bits=8,
        fps_num=24,
        fps_den=1,
        num_frames=frames,
        has_alpha=False,
        y4m_problem=None,
        props={},
        zones=[],
    )
    return EncodeSpec(
        python=vs_python,
        worker=worker,
        script=LONG_SCRIPT,
        node=0,
        adapter=adapter,
        encoder_command=adapter.build_args(sys.executable, output, node, options={}, extra_args=[]),
        expected_frames=frames if expected is None else expected,
        script_args={"frames": str(frames), **(args or {})},
    )


async def _wait_for_frame(recorder: Recorder, frame: int, seconds: float = 30.0) -> None:
    async with asyncio.timeout(seconds):
        while recorder.last_frame < frame:
            await recorder.wake.wait()
            recorder.wake.clear()


async def test_success(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    output = tmp_path / "out.txt"
    recorder = Recorder()
    result = await EncodeRun(_spec(vs_python, worker, output, FakeEncoder(), 500), recorder).run()

    assert result.status is Status.DONE, result.reason
    assert (result.worker_exit, result.encoder_exit) == (0, 0)
    assert result.frames_written == 500
    header_bytes = len(b"YUV4MPEG2 C420 W64 H48 F24:1 Ip A0:0 XLENGTH=500\n")
    assert int(output.read_text()) == header_bytes + 500 * FRAME_BYTES
    assert "read" in recorder.logs("encoder")


async def test_encoder_failure_gives_broken_pipe(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    adapter = FakeEncoder(fail_after=200 * FRAME_BYTES)
    result = await EncodeRun(_spec(vs_python, worker, tmp_path / "o.txt", adapter, 20000), Recorder()).run()

    assert result.status is Status.FAILED
    assert result.encoder_exit == 7
    assert result.worker_exit == ExitCode.BROKEN_PIPE
    assert result.reason is not None
    assert "simulated failure" in result.reason


async def test_filter_error_mid_stream_fails_even_if_encoder_succeeds(
    vs_python: Path, worker: Path, tmp_path: Path
) -> None:
    spec = _spec(vs_python, worker, tmp_path / "o.txt", FakeEncoder(), 1000, args={"fail_at": "300"})
    result = await EncodeRun(spec, Recorder()).run()

    assert result.encoder_exit == 0, "the encoder only saw end-of-file"
    assert result.worker_exit == ExitCode.UNEXPECTED
    assert result.status is Status.FAILED
    assert result.reason is not None
    assert "simulated filter failure" in result.reason


async def test_killed_worker_fails(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    recorder = Recorder()
    run = EncodeRun(_spec(vs_python, worker, tmp_path / "o.txt", FakeEncoder(chunk_delay=0.01), 20000), recorder)

    task = asyncio.create_task(run.run())
    await _wait_for_frame(recorder, 100)
    assert run._worker is not None
    run._worker.kill()
    result = await task

    assert result.status is Status.FAILED
    assert result.encoder_exit == 0
    assert result.frames_written < 20000


async def test_frame_count_mismatch_fails(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    spec = _spec(vs_python, worker, tmp_path / "o.txt", FakeEncoder(), 100, expected=120)
    result = await EncodeRun(spec, Recorder()).run()

    assert result.status is Status.FAILED
    assert result.reason is not None
    assert "120" in result.reason


async def test_pause_resume_stop(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    recorder = Recorder()
    run = EncodeRun(_spec(vs_python, worker, tmp_path / "o.txt", FakeEncoder(chunk_delay=0.005), 20000), recorder)

    task = asyncio.create_task(run.run())
    await _wait_for_frame(recorder, 200)

    await run.pause()
    await asyncio.sleep(0.5)  # longer than the worker's progress interval (0.25 s)
    paused_at = recorder.last_frame
    await asyncio.sleep(0.5)
    still_at = recorder.last_frame

    await run.resume()
    await _wait_for_frame(recorder, still_at + 100)
    resumed_at = recorder.last_frame

    await run.stop()
    result = await task
    assert result.status is Status.CANCELLED
    assert result.encoder_exit == 0, "the encoder only saw end-of-file"
    assert still_at == paused_at, "no frames may be written while paused"
    assert resumed_at > still_at


@pytest.mark.skipif(sys.platform != "win32", reason="the stdin lock only exists on Windows")
async def test_script_that_peeks_at_stdin_does_not_hang(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    """
    A script may peek at stdin while it loads. numpy does, through the C runtime's fstat().

    The worker's command reader used to wait in a read on stdin.
    On Windows, that read blocks a peek on the same pipe, so the worker hung forever.
    """
    spec = _spec(vs_python, worker, tmp_path / "o.txt", FakeEncoder(), 10, args={"peek_stdin": "0.5"})
    async with asyncio.timeout(20):  # normally about 2 seconds
        result = await EncodeRun(spec, Recorder()).run()

    assert result.status is Status.DONE, result.reason


async def test_stop_before_the_processes_start_cancels(vs_python: Path, worker: Path, tmp_path: Path) -> None:
    run = EncodeRun(_spec(vs_python, worker, tmp_path / "o.txt", FakeEncoder(chunk_delay=0.005), 20000), Recorder())

    await run.stop()  # as if Cancel came while the processes were starting
    async with asyncio.timeout(30):  # the full encode takes about 100 seconds
        result = await run.run()

    assert result.status is Status.CANCELLED
    assert result.frames_written < 20000


async def test_mux_stop_before_the_process_starts_cancels() -> None:
    run = MuxRun([sys.executable, "-c", "import time; time.sleep(60)"], Recorder())

    await run.stop()
    async with asyncio.timeout(30):
        result = await run.run()

    assert result.status is Status.CANCELLED


async def test_missing_python_raises(worker: Path, tmp_path: Path) -> None:
    spec = _spec(tmp_path / "missing" / "python.exe", worker, tmp_path / "o.txt", FakeEncoder(), 10)
    with pytest.raises(FileNotFoundError):
        await EncodeRun(spec, Recorder()).run()

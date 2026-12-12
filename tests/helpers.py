"""
Test doubles and builders shared by the runner, scheduler, server and UI tests.

Helpers that tests import by name live here; fixtures live in ``conftest.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import ClassVar, override

from kazesynth.adapters import Adapter, OptionValue, options_to_args
from kazesynth.config.settings import Settings
from kazesynth.core.annexb import Codec
from kazesynth.core.events import JobChanged, MuxProgress, Progress, TaskChanged, TaskOutput
from kazesynth.core.model import EncoderSettings, JobSpec, State, TrackSpec
from kazesynth.core.paths import Paths
from kazesynth.ipc.client import RemoteScheduler
from kazesynth.ipc.control import ControlEvent, read_info
from kazesynth.ipc.server import serve_jobs
from kazesynth_worker.protocol import NodeInfo, OutputFormat

TESTS_DIR = Path(__file__).parent
SCRIPTS_DIR = TESTS_DIR / "scripts"
PATTERNS = SCRIPTS_DIR / "patterns.vpy"
LONG = SCRIPTS_DIR / "long.vpy"
ZONES = SCRIPTS_DIR / "zones.vpy"


class FakeAdapter(Adapter):
    """Runs ``fake_encoder.py``. Job options become its command line options."""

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


class FakeVideo(FakeAdapter):
    name = "fake-video"
    stream = Codec.H264  # with --annexb-keyint, fake_encoder.py writes H.264


class FakeAudio(FakeAdapter):
    name = "fake-audio"
    input_format = OutputFormat.W64


FAKES: Mapping[str, Adapter] = {"fake-video": FakeVideo(), "fake-audio": FakeAudio()}


class Recorder[E]:
    """Collects events. ``wait_until`` waits for a condition on them."""

    def __init__(self) -> None:
        self.events: list[E] = []
        self._wake = asyncio.Event()

    def __call__(self, event: E) -> None:
        self.events.append(event)
        self._wake.set()

    async def wait_until(self, condition: Callable[[], bool], seconds: float = 30.0) -> None:
        """Wait until ``condition()`` holds. Each new event checks it again."""
        async with asyncio.timeout(seconds):
            while not condition():
                await self._wake.wait()
                self._wake.clear()


class PowerRecorder:
    """Stands in for ``kazesynth.power``: it records the calls instead of talking to the system."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.supported = True  # what can_shut_down returns
        self.refuse = False  # shut_down raises OSError, as when the user may not shut the computer down

    def hold_awake(self) -> None:
        self.calls.append("hold")

    def release_awake(self) -> None:
        self.calls.append("release")

    def can_shut_down(self) -> bool:
        return self.supported

    def shut_down(self) -> None:
        if self.refuse:
            raise OSError("not allowed")
        self.calls.append("shutdown")


class SchedulerRecorder(Recorder[ControlEvent]):
    """Collects the events of a scheduler, or of a client connected to one."""

    def job_states(self, job_id: int) -> list[State]:
        return [e.state for e in self.events if isinstance(e, JobChanged) and e.job_id == job_id]

    def task_runs(self, job_id: int) -> list[int]:
        """Task indexes in the order they started running."""
        return [
            e.index
            for e in self.events
            if isinstance(e, TaskChanged) and e.job_id == job_id and e.state == State.RUNNING
        ]

    def frames(self, job_id: int) -> list[int]:
        """The frames of the encode progress events of a job, in order."""
        return [
            e.event.frame
            for e in self.events
            if isinstance(e, TaskOutput) and e.job_id == job_id and isinstance(e.event, Progress)
        ]

    def has_progress(self, job_id: int) -> bool:
        return any(
            isinstance(e, TaskOutput) and e.job_id == job_id and isinstance(e.event, Progress | MuxProgress)
            for e in self.events
        )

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


def nal(header: bytes, payload: bytes = b"\x80", *, long: bool = False) -> bytes:
    """
    One Annex B NAL unit, with a 4-byte start code when ``long``.
    For a slice, the first bit of ``payload`` set means "first slice of a new picture".
    """
    return (b"\x00\x00\x00\x01" if long else b"\x00\x00\x01") + header + payload


def h264_stream(frames: int, keyint: int) -> bytes:
    """
    A fake H.264 stream, the same as ``fake_encoder.py --annexb-keyint``.
    Each IDR has an SPS and a PPS, with 4-byte start codes, like x264.
    """
    stream = b""
    for frame in range(frames):
        if frame % keyint == 0:
            stream += nal(b"\x67", b"\x88", long=True) + nal(b"\x68", b"\x88", long=True) + nal(b"\x65", b"\x88")
        else:
            stream += nal(b"\x41", b"\x9a")
        stream += f"{frame:08x}".encode("ascii")
    return stream


def payloads(stream: bytes) -> list[int]:
    """The frame numbers that ``h264_stream`` and ``fake_encoder.py`` write after each slice."""
    return [int(number, 16) for number in re.findall(rb"\x00\x00\x01(?:\x65\x88|\x41\x9a)([0-9a-f]{8})", stream)]


Y4M_WIDTH, Y4M_HEIGHT = 128, 96  # x265 refuses smaller frames


def flat_y4m(lumas: Iterable[int]) -> bytes:
    """A Y4M clip for real encoders: one flat frame for each luma value."""
    size = Y4M_WIDTH * Y4M_HEIGHT
    data = bytearray(f"YUV4MPEG2 W{Y4M_WIDTH} H{Y4M_HEIGHT} F24:1 Ip A1:1 C420jpeg\n".encode("ascii"))
    for luma in lumas:
        data += b"FRAME\n" + bytes([luma]) * size + bytes([128]) * (size // 2)
    return bytes(data)


def failing_spec(tmp_path: Path) -> JobSpec:
    """A job that fails at once, without VapourSynth: its Python does not exist."""
    return JobSpec(
        name="broken",
        script=tmp_path / "a.vpy",
        python=tmp_path / "no-python.exe",
        tracks=(TrackSpec(node=0, encoder=EncoderSettings("fake-video"), output=tmp_path / "v.bin"),),
    )


def slow_spec(vs_python: Path, out: Path, name: str = "slow", frames: int = 3000) -> JobSpec:
    """One video track. The default 3000 frames take about two seconds."""
    return JobSpec(
        name=name,
        script=LONG,
        python=vs_python,
        script_args={"frames": str(frames)},
        tracks=(
            TrackSpec(node=0, encoder=EncoderSettings("fake-video", options={"chunk-delay": 0.01}), output=out / "v"),
        ),
    )


async def start_host(
    paths: Paths, worker: Path, *, grace: float | None = 60.0, poll_interval: float = 0.05
) -> asyncio.Task[None]:
    """Run ``serve_jobs`` as a task. Returns once clients can connect."""
    host = asyncio.create_task(
        serve_jobs(paths, Settings(), worker, background=True, grace=grace, adapters=FAKES, poll_interval=poll_interval)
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


async def connected(paths: Paths, recorder: SchedulerRecorder | None = None) -> RemoteScheduler:
    client = RemoteScheduler(paths, on_event=recorder or SchedulerRecorder())
    assert await client.connect(start=False)
    return client

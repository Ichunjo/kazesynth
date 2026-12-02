"""
Test doubles and builders shared by the runner, scheduler, server and UI tests.

Helpers that tests import by name live here; fixtures live in ``conftest.py``.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import ClassVar, override

from kazesynth.adapters import Adapter, OptionValue, options_to_args
from kazesynth.model import EncoderSettings, JobSpec, State, TrackSpec
from kazesynth.runner import MuxProgress, Progress
from kazesynth.scheduler import JobChanged, SchedulerEvent, TaskChanged, TaskOutput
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


class SchedulerRecorder(Recorder[SchedulerEvent]):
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


def slow_spec(vs_python: Path, out: Path, name: str = "slow") -> JobSpec:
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

"""Finding and validating the Python environment that runs a script."""

import asyncio
import os
import sys
from pathlib import Path
from typing import NamedTuple

from kazesynth_worker.protocol import EventType

from .workerio import WorkerError, run_worker

VENV_NAMES = (".venv", "venv")
VALIDATE_TIMEOUT = 60.0


class Candidate(NamedTuple):
    python: Path
    source: str


class EnvironmentInfo(NamedTuple):
    python: Path
    python_version: str
    vapoursynth_version: str
    vapoursynth_api: str


def venv_python(venv: Path) -> Path:
    if sys.platform == "win32":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def _is_own_environment(venv: Path) -> bool:
    try:
        return venv.resolve() == Path(sys.prefix).resolve()
    except OSError:
        return False


def _is_venv(path: Path) -> bool:
    return (path / "pyvenv.cfg").is_file() and venv_python(path).is_file()


def find_candidates(script: Path, environ: dict[str, str] | None = None) -> list[Candidate]:
    """
    Return interpreters that may run ``script``, best first.

    First a ``.venv`` or ``venv`` folder next to the script or in a parent, then ``VIRTUAL_ENV``.
    """
    environ = dict(os.environ) if environ is None else environ
    candidates: list[Candidate] = []
    seen: set[Path] = set()

    def add(python: Path, source: str) -> None:
        resolved = python.resolve()
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(Candidate(python=python, source=source))

    for folder in script.resolve().parents:
        for name in VENV_NAMES:
            venv = folder / name
            if _is_venv(venv):
                add(venv_python(venv), f"venv found at {venv}")

    active = environ.get("VIRTUAL_ENV")
    # `uv run kaze` sets VIRTUAL_ENV to Kazé's own venv. That is never the
    # script's environment, even if it can import VapourSynth.
    if active and _is_venv(Path(active)) and not _is_own_environment(Path(active)):
        add(venv_python(Path(active)), "active VIRTUAL_ENV")

    return candidates


async def validate(python: Path, worker: Path) -> EnvironmentInfo:
    """Check that ``python`` can run the worker and import VapourSynth."""
    try:
        async with asyncio.timeout(VALIDATE_TIMEOUT):
            output = await run_worker(python, worker, "env")
    except TimeoutError:
        raise WorkerError(f"The worker did not finish within {VALIDATE_TIMEOUT} seconds") from None
    for event in output.events:
        if event["type"] == EventType.ENV:
            return EnvironmentInfo(
                python=python,
                python_version=event["python_version"],
                vapoursynth_version=event["vapoursynth_version"],
                vapoursynth_api=event["vapoursynth_api"],
            )
    raise WorkerError("The worker did not report its environment")

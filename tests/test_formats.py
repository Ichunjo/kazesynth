"""The worker's Y4M, WAV and W64 output must match vspipe byte for byte."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from kazesynth.run.workerio import script_arg_options


def _vspipe(vspipe: str, script: Path, container: str, node: int, args: dict[str, str]) -> bytes:
    options: list[str] = []
    for key, value in args.items():
        options += ["-a", f"{key}={value}"]
    command = [vspipe, "-c", container, "-o", str(node), *options, str(script), "-"]
    return subprocess.run(command, capture_output=True, check=True).stdout


def _worker(python: Path, worker: Path, script: Path, fmt: str, node: int, args: dict[str, str]) -> bytes:
    command = [str(python), str(worker), "render", str(script), "--node", str(node), "--format", fmt]
    return subprocess.run(command + script_arg_options(args), capture_output=True, check=True).stdout


@pytest.mark.parametrize("fmt", ["YUV420P8", "YUV420P10", "YUV422P12", "YUV444P16", "GRAY8", "GRAY16"])
@pytest.mark.parametrize("width", ["64", "642"], ids=["contiguous", "padded"])
def test_y4m_matches_vspipe(
    vs_python: Path, worker: Path, vspipe: str, patterns_script: Path, fmt: str, width: str
) -> None:
    args = {"fmt": fmt, "width": width}
    expected = _vspipe(vspipe, patterns_script, "y4m", 0, args)
    assert _worker(vs_python, worker, patterns_script, "y4m", 0, args) == expected


@pytest.mark.parametrize("container", ["wav", "w64"])
@pytest.mark.parametrize(
    ("bits", "is_float", "channels"),
    [("16", "0", "1"), ("16", "0", "2"), ("24", "0", "1"), ("24", "0", "6"), ("32", "0", "3"), ("32", "1", "2")],
)
def test_audio_matches_vspipe(
    vs_python: Path,
    worker: Path,
    vspipe: str,
    patterns_script: Path,
    container: str,
    bits: str,
    is_float: str,
    channels: str,
) -> None:
    args = {"abits": bits, "afloat": is_float, "achannels": channels}
    expected = _vspipe(vspipe, patterns_script, container, 1, args)
    assert _worker(vs_python, worker, patterns_script, container, 1, args) == expected


def test_prints_do_not_corrupt_frames(vs_python: Path, worker: Path, vspipe: str, patterns_script: Path) -> None:
    expected = _vspipe(vspipe, patterns_script, "y4m", 0, {})
    command = [str(vs_python), str(worker), "render", str(patterns_script), "--node", "0", "--format", "y4m"]
    result = subprocess.run([*command, "--arg", "noisy=1"], capture_output=True, check=True)
    assert result.stdout == expected
    stderr = result.stderr.decode()
    assert "hello from the script on stdout" in stderr
    assert "hello from the script on stderr" in stderr


def test_wav_over_4_gib_has_unknown_sizes(vs_python: Path, worker: Path, patterns_script: Path) -> None:
    """vspipe refuses this audio. The worker writes 0xFFFFFFFF sizes, like ffmpeg on a pipe."""
    args = {"abits": "32", "achannels": "6", "asamples": "200000000"}  # 6 ch x 4 bytes x 200M = 4.8 GB
    command = [str(vs_python), str(worker), "render", str(patterns_script), "--node", "1", "--format", "wav"]
    process = subprocess.Popen(
        command + script_arg_options(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL
    )
    assert process.stdout is not None
    header = process.stdout.read(68)
    process.kill()
    process.wait()

    assert header[:4] == b"RIFF"
    assert header[4:8] == b"\xff\xff\xff\xff", "RIFF size"
    assert header[60:64] == b"data"
    assert header[64:68] == b"\xff\xff\xff\xff", "data size"

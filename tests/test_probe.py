"""The probe reports the frame props and the zones that the encoders need."""

from __future__ import annotations

from pathlib import Path

import pytest

from kazesynth.workerio import WorkerError, probe

PROPS_SCRIPT = Path(__file__).parent / "scripts" / "props.vpy"
ZONES_SCRIPT = Path(__file__).parent / "scripts" / "zones.vpy"


async def test_probe_reads_the_props_of_frame_0(vs_python: Path, worker: Path) -> None:
    outputs, logs = await probe(vs_python, worker, PROPS_SCRIPT, {})

    tagged = outputs[0]
    assert tagged["kind"] == "video"
    assert tagged["bits"] == 10
    assert tagged["props"] == {
        "matrix": 9,
        "transfer": 16,
        "primaries": 9,
        "range": 1,
        "chroma_location": 2,
        "sar_num": 4,
        "sar_den": 3,
    }

    bare = outputs[1]
    assert bare["kind"] == "video"
    assert bare["props"] == {}, "a missing prop is left out, never guessed"

    # A frame that fails does not fail the probe. The render reports the error later.
    broken = outputs[2]
    assert broken["kind"] == "video"
    assert broken["props"] == {}
    assert any("Output 2: cannot read the props of frame 0" in line for line in logs)


async def test_probe_reads_the_zones(vs_python: Path, worker: Path) -> None:
    outputs, _logs = await probe(vs_python, worker, ZONES_SCRIPT, {})

    video = outputs[0]
    assert video["kind"] == "video"
    assert video["zones"] == [
        {"start": 0, "end": 9, "option": "b", "value": 1.5},
        {"start": 50, "end": 99, "option": "q", "value": 20},
    ]

    other = outputs[2]
    assert other["kind"] == "video"
    assert other["zones"] == []
    assert "zones" not in outputs[1]


async def test_probe_fails_on_invalid_zones(vs_python: Path, worker: Path) -> None:
    with pytest.raises(WorkerError, match=r"KAZE_ZONES, output 2: \(0, 50, \{'b': 2\}\) needs"):
        await probe(vs_python, worker, ZONES_SCRIPT, {"zones": "[(0, 50, {'b': 2})]"})

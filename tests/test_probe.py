"""The probe reports the frame props that the encoders need."""

from __future__ import annotations

from pathlib import Path

from kazesynth.workerio import probe

PROPS_SCRIPT = Path(__file__).parent / "scripts" / "props.vpy"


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

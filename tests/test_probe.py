from __future__ import annotations

from pathlib import Path

import pytest

from kazesynth.core.model import NodeRef
from kazesynth.run.workerio import WorkerError, find_output, probe
from kazesynth_worker.protocol import AudioNodeInfo, NodeInfo, VideoNodeInfo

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


def _video(index: int) -> VideoNodeInfo:
    return VideoNodeInfo(
        index=index,
        kind="video",
        width=64,
        height=48,
        format="YUV420P8",
        bits=8,
        fps_num=24,
        fps_den=1,
        num_frames=10,
        has_alpha=False,
        y4m_problem=None,
        props={},
        zones=[],
    )


def _audio(index: int) -> AudioNodeInfo:
    return AudioNodeInfo(
        index=index,
        kind="audio",
        sample_rate=48000,
        channels=2,
        channel_layout=3,
        bits=16,
        sample_type="integer",
        num_samples=4800,
        num_frames=2,
    )


# The layout that vsview.set_output gives: each output takes the next free index.
OUTPUTS: dict[int, NodeInfo] = {0: _video(0), 1: _audio(1), 2: _video(2), 3: _audio(3), 5: _video(5)}


@pytest.mark.parametrize(
    ("node", "video", "index"),
    [
        (3, False, 3),
        ("first", True, 0),
        ("last", True, 5),
        ("first", False, 1),
        ("last", False, 3),
    ],
)
def test_find_output(node: NodeRef, video: bool, index: int) -> None:
    assert find_output(OUTPUTS, node, video=video)["index"] == index


def test_find_output_without_a_match() -> None:
    with pytest.raises(ValueError, match=r"Output 4 does not exist\. Outputs: \[0, 1, 2, 3, 5\]"):
        find_output(OUTPUTS, 4, video=True)
    with pytest.raises(ValueError, match=r'There is no audio output for node "last"\. Outputs: \[0, 2\]'):
        find_output({0: _video(0), 2: _video(2)}, "last", video=False)

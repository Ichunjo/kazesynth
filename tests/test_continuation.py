"""Continuing a stopped encode: part files, the frame to start from, and the join."""

from __future__ import annotations

from pathlib import Path

import pytest

from kazesynth.core.annexb import Codec
from kazesynth.core.exception import TaskFailedError
from kazesynth.run.continuation import Plan, Segment, existing_parts, finish, part_path, prepare, shift_zones
from kazesynth_worker.protocol import Zone

from .helpers import h264_stream

# A cut at frame 20 of a 10-frame GOP stream is the byte length of 20 frames.
CUT_20 = len(h264_stream(20, keyint=10))
CUT_10 = len(h264_stream(10, keyint=10))


def test_part_names_keep_the_extension(tmp_path: Path) -> None:
    assert part_path(tmp_path / "ep01_0.hevc", 2) == tmp_path / "ep01_0.part2.hevc"


def test_parts_stop_at_the_first_gap(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    for number in (1, 3):
        part_path(output, number).write_bytes(b"")
    assert existing_parts(output) == [part_path(output, 1)]


def test_no_partial_output_starts_from_frame_0(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    assert prepare(output, Codec.H264, 100) == Plan(0, (), output)


def test_the_output_is_the_first_segment(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    output.write_bytes(h264_stream(25, keyint=10))
    assert prepare(output, Codec.H264, 100) == Plan(20, (Segment(output, CUT_20),), part_path(output, 1))


def test_each_part_adds_its_frames(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    output.write_bytes(h264_stream(25, keyint=10))
    part_path(output, 1).write_bytes(h264_stream(17, keyint=10))
    plan = prepare(output, Codec.H264, 100)
    assert plan == Plan(30, (Segment(output, CUT_20), Segment(part_path(output, 1), CUT_10)), part_path(output, 2))


def test_parts_after_one_without_a_cut_are_deleted(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    output.write_bytes(h264_stream(25, keyint=10))
    part_path(output, 1).write_bytes(h264_stream(5, keyint=10))  # stopped before its second IDR
    part_path(output, 2).write_bytes(h264_stream(25, keyint=10))
    assert prepare(output, Codec.H264, 100) == Plan(20, (Segment(output, CUT_20),), part_path(output, 1))
    assert existing_parts(output) == []


def test_an_output_without_a_cut_starts_again(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    output.write_bytes(h264_stream(5, keyint=10))
    part_path(output, 1).write_bytes(h264_stream(25, keyint=10))
    assert prepare(output, Codec.H264, 100) == Plan(0, (), output)
    assert existing_parts(output) == [], "parts of an older encode are deleted"


def test_a_partial_output_longer_than_the_clip_fails(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    output.write_bytes(h264_stream(25, keyint=10))
    with pytest.raises(TaskFailedError, match="Retry"):
        prepare(output, Codec.H264, 20)


def test_finish_joins_the_segments_and_deletes_the_parts(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    first, second, last = h264_stream(25, keyint=10), h264_stream(17, keyint=10), h264_stream(13, keyint=10)
    output.write_bytes(first)
    part_path(output, 1).write_bytes(second)
    plan = prepare(output, Codec.H264, 43)
    assert (plan.start, plan.target) == (30, part_path(output, 2))
    plan.target.write_bytes(last)  # what the encoder writes

    finish(output, plan, Codec.H264, 43)
    assert output.read_bytes() == first[:CUT_20] + second[:CUT_10] + last
    assert existing_parts(output) == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["v.264"]


def test_finish_keeps_the_files_when_the_new_part_is_short(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    output.write_bytes(h264_stream(25, keyint=10))
    plan = prepare(output, Codec.H264, 40)
    plan.target.write_bytes(h264_stream(12, keyint=10))
    with pytest.raises(TaskFailedError, match="12 frames instead of 20"):
        finish(output, plan, Codec.H264, 40)
    assert output.read_bytes() == h264_stream(25, keyint=10)
    assert existing_parts(output) == [part_path(output, 1)]


def test_finish_does_nothing_without_segments(tmp_path: Path) -> None:
    output = tmp_path / "v.264"
    output.write_bytes(b"encoded from frame 0")
    finish(output, Plan(0, (), output), Codec.H264, 100)
    assert output.read_bytes() == b"encoded from frame 0"


def test_shift_zones() -> None:
    zones = [
        Zone(start=0, end=9, option="b", value=0.5),
        Zone(start=15, end=30, option="q", value=20),
        Zone(start=40, end=50, option="b", value=2.0),
    ]
    assert shift_zones(zones, 20) == [
        Zone(start=0, end=10, option="q", value=20),
        Zone(start=20, end=30, option="b", value=2.0),
    ]


def test_shift_zones_with_an_end_cuts_them_to_the_range() -> None:
    zones = [
        Zone(start=0, end=9, option="b", value=0.5),
        Zone(start=15, end=30, option="q", value=20),
        Zone(start=40, end=50, option="b", value=2.0),
    ]
    assert shift_zones(zones, 5, 40) == [
        Zone(start=0, end=4, option="b", value=0.5),
        Zone(start=10, end=25, option="q", value=20),
    ], "frame 40 is the first frame after the range, so the last zone is out"
    assert shift_zones(zones, 20, 25) == [Zone(start=0, end=4, option="q", value=20)]

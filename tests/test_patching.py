"""Patch plans and splices: synthetic H.264 streams, plus real x264 and x265 streams decoded by ffmpeg."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kazesynth.core.annexb import Codec, scan
from kazesynth.core.exception import TaskFailedError
from kazesynth.core.model import FrameRange
from kazesynth.run.patching import Piece, finish, parse_ranges, piece_node, prepare
from kazesynth_worker.protocol import VideoNodeInfo, Zone

from .helpers import flat_y4m, h264_stream, payloads


def _stream(tmp_path: Path, frames: int = 100, keyint: int = 10) -> Path:
    output = tmp_path / "v.264"
    output.write_bytes(h264_stream(frames, keyint))
    return output


def _spans(pieces: tuple[Piece, ...]) -> list[tuple[int, int]]:
    return [(piece.start, piece.end) for piece in pieces]


# Ranges


def test_parse_ranges() -> None:
    assert parse_ranges("1200-1450 30000-30200") == (FrameRange(1200, 1450), FrameRange(30000, 30200))
    assert parse_ranges(" 5, 7-9 ") == (FrameRange(5, 5), FrameRange(7, 9))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Give at least one frame range"),
        ("1200..1450", "'1200..1450' is not a frame range"),
        ("-5", "'-5' is not a frame range"),
        ("9-5", "must have 0 <= start <= end"),
    ],
)
def test_parse_ranges_refuses_bad_text(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_ranges(text)


def test_frame_range_text() -> None:
    assert [str(frames) for frames in (FrameRange(3, 3), FrameRange(3, 8))] == ["3", "3-8"]


# Plans


def test_ranges_grow_to_the_idr_frames_around_them(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    (piece,) = prepare(output, Codec.H264, [FrameRange(15, 25)], 100)
    assert piece == Piece(
        10, 30, len(h264_stream(10, keyint=10)), len(h264_stream(30, keyint=10)), tmp_path / "v.patch1.264"
    )
    assert piece.range == FrameRange(10, 29)


def test_a_range_on_idr_frames_does_not_grow(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    assert _spans(prepare(output, Codec.H264, [FrameRange(20, 29)], 100)) == [(20, 30)]


def test_the_start_and_the_end_of_the_stream_are_cuts(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    first, last = prepare(output, Codec.H264, [FrameRange(95, 99), FrameRange(0, 3)], 100)
    assert (first.start, first.first_byte) == (0, 0)
    assert (last.end, last.last_byte) == (100, output.stat().st_size)


def test_pieces_that_overlap_or_touch_are_merged(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    ranges = [FrameRange(31, 35), FrameRange(15, 25), FrameRange(22, 24), FrameRange(70, 70)]
    pieces = prepare(output, Codec.H264, ranges, 100)
    assert _spans(pieces) == [(10, 40), (70, 80)]
    assert [piece.target.name for piece in pieces] == ["v.patch1.264", "v.patch2.264"]


def test_prepare_deletes_the_pieces_of_an_older_patch(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    for number in (1, 2):
        (tmp_path / f"v.patch{number}.264").write_bytes(b"older")
    prepare(output, Codec.H264, [FrameRange(15, 15)], 100)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["v.264"]


@pytest.mark.parametrize(
    ("frames", "keyint", "ranges", "total", "message"),
    [
        (100, 10, [FrameRange(5, 5)], 120, "v.264 has 100 frames, but the clip has 120"),
        (100, 10, [FrameRange(5, 100)], 100, r"The range 5-100 is outside the clip \(0 to 99\)"),
        (100, 100, [FrameRange(5, 6)], 100, "The patch covers the whole clip"),
        (100, 50, [FrameRange(5, 6), FrameRange(60, 60)], 100, "The patch covers the whole clip"),
    ],
)
def test_prepare_refuses(
    tmp_path: Path, frames: int, keyint: int, ranges: list[FrameRange], total: int, message: str
) -> None:
    output = _stream(tmp_path, frames, keyint)
    with pytest.raises(TaskFailedError, match=message):
        prepare(output, Codec.H264, ranges, total)


def test_prepare_needs_the_stream(tmp_path: Path) -> None:
    with pytest.raises(TaskFailedError, match=r"v\.264 does not exist"):
        prepare(tmp_path / "v.264", Codec.H264, [FrameRange(5, 5)], 100)


def test_piece_node_has_the_frames_and_zones_of_the_piece(tmp_path: Path) -> None:
    node = VideoNodeInfo(
        kind="video",
        index=0,
        width=64,
        height=48,
        format="YUV420P8",
        bits=8,
        fps_num=24,
        fps_den=1,
        num_frames=100,
        has_alpha=False,
        y4m_problem=None,
        props={},
        zones=[Zone(start=5, end=15, option="b", value=1.5), Zone(start=50, end=60, option="q", value=20)],
    )
    piece = Piece(10, 30, 0, 0, tmp_path / "v.patch1.264")
    sliced = piece_node(node, piece)
    assert (sliced["num_frames"], sliced["zones"]) == (20, [Zone(start=0, end=5, option="b", value=1.5)])
    assert node["num_frames"] == 100, "the node itself does not change"


# Splices


def _encode_pieces(pieces: tuple[Piece, ...]) -> None:
    """Write each piece like the fake encoder: its frames are numbered from 0."""
    for piece in pieces:
        piece.target.write_bytes(h264_stream(piece.frames, keyint=10))


def test_finish_splices_the_pieces_and_deletes_them(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    pieces = prepare(output, Codec.H264, [FrameRange(15, 15), FrameRange(55, 65)], 100)
    _encode_pieces(pieces)
    finish(output, pieces, Codec.H264)

    assert payloads(output.read_bytes()) == [*range(10), *range(10), *range(20, 50), *range(20), *range(70, 100)]
    assert scan(output, Codec.H264).frames == 100
    assert sorted(path.name for path in tmp_path.iterdir()) == ["v.264"]


def test_finish_splices_at_the_start_and_the_end(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    pieces = prepare(output, Codec.H264, [FrameRange(0, 0), FrameRange(99, 99)], 100)
    _encode_pieces(pieces)
    finish(output, pieces, Codec.H264)
    assert payloads(output.read_bytes()) == [*range(10), *range(10, 90), *range(10)]


def test_finish_keeps_the_files_when_a_piece_is_short(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    pieces = prepare(output, Codec.H264, [FrameRange(15, 15)], 100)
    pieces[0].target.write_bytes(h264_stream(9, keyint=10))
    with pytest.raises(TaskFailedError, match=r"The piece v\.patch1\.264 has 9 frames instead of 10"):
        finish(output, pieces, Codec.H264)
    assert output.read_bytes() == h264_stream(100, keyint=10)
    assert pieces[0].target.exists()


def test_finish_refuses_a_piece_with_other_parameter_sets(tmp_path: Path) -> None:
    output = _stream(tmp_path)
    pieces = prepare(output, Codec.H264, [FrameRange(15, 15)], 100)
    pieces[0].target.write_bytes(h264_stream(10, keyint=10).replace(b"\x67\x88", b"\x67\x89"))
    with pytest.raises(TaskFailedError, match=r"The stream headers \(SPS, PPS\) of v.patch1.264 differ"):
        finish(output, pieces, Codec.H264)
    assert output.read_bytes() == h264_stream(100, keyint=10)


# Real encoders


def _encode(binary: str, codec: Codec, lumas: list[int], output: Path) -> None:
    """Encode like Kazé does: with --frames, and IDR frames every 20 frames."""
    common = ["--frames", str(len(lumas)), "--keyint", "20", "--scenecut", "0"]
    if codec is Codec.H264:
        command = [binary, "--demuxer", "y4m", *common, "--output", str(output), "-"]
    else:
        command = [binary, "--y4m", "--input", "-", "--no-open-gop", *common, "--output", str(output)]
    subprocess.run(command, input=flat_y4m(lumas), capture_output=True, check=True)


def _decode(ffmpeg: str, codec: Codec, stream: Path, frames: int) -> list[bytes]:
    """The decoded frames, in their own pixel format. ffmpeg must not report any error."""
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-f", str(codec), "-i", str(stream), "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    )
    assert result.stderr == b""
    size, left = divmod(len(result.stdout), frames)
    assert left == 0
    return [result.stdout[index * size : (index + 1) * size] for index in range(frames)]


@pytest.mark.parametrize(("encoder", "codec"), [("x264", Codec.H264), ("x265", Codec.HEVC)])
def test_real_streams_splice_cleanly(encoder: str, codec: Codec, tmp_path: Path) -> None:
    """After the splice, every frame decodes exactly like it did in its own stream."""
    binary, ffmpeg = shutil.which(encoder), shutil.which("ffmpeg")
    if binary is None or ffmpeg is None:
        pytest.skip(f"{encoder} or ffmpeg is not in PATH")
    output = tmp_path / "v.stream"
    _encode(binary, codec, [16 + frame * 3 for frame in range(60)], output)
    before = _decode(ffmpeg, codec, output, 60)

    (piece,) = prepare(output, codec, [FrameRange(25, 30)], 60)
    assert (piece.start, piece.end) == (20, 40)
    _encode(binary, codec, [235 - frame * 3 for frame in range(20)], piece.target)
    patched = _decode(ffmpeg, codec, piece.target, 20)
    finish(output, (piece,), codec)

    assert _decode(ffmpeg, codec, output, 60) == before[:20] + patched + before[40:]
    assert tuple(cut.frame for cut in scan(output, codec).cuts) == (20, 40)

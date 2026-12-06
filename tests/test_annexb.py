"""Cut points in raw H.264 and HEVC streams: synthetic NAL units, plus real x264 and x265 streams."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kazesynth.annexb import Codec, Cut, Scan, scan

from .helpers import h264_stream, nal

# HEVC NAL headers: type << 1, then layer 0 and temporal ID 1.
TRAIL_R = b"\x02\x01"
RADL_N = b"\x0c\x01"
IDR_W_RADL = b"\x26\x01"
IDR_N_LP = b"\x28\x01"
CRA = b"\x2a\x01"
VPS, SPS, PPS = b"\x40\x01", b"\x42\x01", b"\x44\x01"
SUFFIX_SEI = b"\x50\x01"


def _scan(tmp_path: Path, data: bytes, codec: Codec = Codec.H264) -> Scan:
    path = tmp_path / "stream"
    path.write_bytes(data)
    return scan(path, codec)


def test_h264_cut_is_before_the_sps_of_the_last_idr(tmp_path: Path) -> None:
    result = _scan(tmp_path, h264_stream(25, keyint=10))
    assert result == Scan(25, Cut(len(h264_stream(20, keyint=10)), 20))


def test_a_stream_cut_inside_a_nal_keeps_its_cut(tmp_path: Path) -> None:
    assert _scan(tmp_path, h264_stream(25, keyint=10)[:-5]) == Scan(25, Cut(len(h264_stream(20, keyint=10)), 20))


def test_an_idr_without_its_slice_is_not_a_cut(tmp_path: Path) -> None:
    """The encoder was killed after the SPS of frame 20: frame 20 does not exist yet."""
    data = h264_stream(20, keyint=10) + nal(b"\x67", b"\x88", long=True)
    assert _scan(tmp_path, data) == Scan(20, Cut(len(h264_stream(10, keyint=10)), 10))


def test_without_a_second_idr_there_is_no_cut(tmp_path: Path) -> None:
    """Non-IDR I-frames are NAL type 1, like P-frames: they are never cut points."""
    assert _scan(tmp_path, h264_stream(30, keyint=100)) == Scan(30, None)


def test_the_slices_of_one_picture_count_once(tmp_path: Path) -> None:
    # The second slice of each picture has first_mb_in_slice = 1 (ue(v) "010").
    idr = nal(b"\x65", b"\x88") + nal(b"\x65", b"\x40")
    p = nal(b"\x41", b"\x9a") + nal(b"\x41", b"\x40")
    data = idr + p + p + idr + p
    assert _scan(tmp_path, data) == Scan(5, Cut(len(idr + p + p), 3))


def test_aud_and_sei_start_the_access_unit(tmp_path: Path) -> None:
    aud, sei = nal(b"\x09", b"\xf0", long=True), nal(b"\x06", b"\x05")
    first = aud + sei + nal(b"\x65") + nal(b"\x41")
    assert _scan(tmp_path, first + aud + sei + nal(b"\x65")) == Scan(3, Cut(len(first), 2))


def test_empty_file(tmp_path: Path) -> None:
    assert _scan(tmp_path, b"") == Scan(0, None)


def test_hevc_cut_is_before_the_parameter_sets_and_after_a_suffix_sei(tmp_path: Path) -> None:
    headers = nal(VPS, long=True) + nal(SPS) + nal(PPS)
    first = headers + nal(IDR_N_LP) + nal(TRAIL_R) + nal(SUFFIX_SEI, b"\x01")
    data = first + headers + nal(IDR_N_LP) + nal(TRAIL_R)
    assert _scan(tmp_path, data, Codec.HEVC) == Scan(4, Cut(len(first), 2))


def test_hevc_idr_with_leading_pictures_is_not_a_cut(tmp_path: Path) -> None:
    start = nal(IDR_N_LP) + nal(TRAIL_R)
    with_radl = start + nal(IDR_W_RADL) + nal(RADL_N) + nal(TRAIL_R)
    assert _scan(tmp_path, with_radl, Codec.HEVC) == Scan(5, None)
    without_radl = start + nal(IDR_W_RADL) + nal(TRAIL_R)
    assert _scan(tmp_path, without_radl, Codec.HEVC) == Scan(4, Cut(len(start), 2))
    assert _scan(tmp_path, start + nal(IDR_W_RADL), Codec.HEVC) == Scan(3, None), "nothing yet shows it has no RADL"


def test_hevc_cra_is_not_a_cut(tmp_path: Path) -> None:
    data = nal(IDR_N_LP) + nal(TRAIL_R) + nal(CRA) + nal(TRAIL_R)
    assert _scan(tmp_path, data, Codec.HEVC) == Scan(4, None)


def test_hevc_extra_layers_do_not_count(tmp_path: Path) -> None:
    layer_1_idr = b"\x28\x09"  # IDR_N_LP of layer 1, like an alpha channel
    data = nal(IDR_N_LP) + nal(layer_1_idr) + nal(TRAIL_R) + nal(IDR_N_LP) + nal(layer_1_idr)
    assert _scan(tmp_path, data, Codec.HEVC) == Scan(3, Cut(len(nal(IDR_N_LP) + nal(layer_1_idr) + nal(TRAIL_R)), 2))


# Real encoders --

WIDTH, HEIGHT, FRAMES = 128, 96, 60  # x265 refuses smaller frames
QPFILE = "0 I -1\n10 i -1\n20 I -1\n30 i -1\n40 I -1\n50 i -1\n"
IDRS = (20, 40)


def _y4m() -> bytes:
    data = bytearray(f"YUV4MPEG2 W{WIDTH} H{HEIGHT} F24:1 Ip A1:1 C420jpeg\n".encode("ascii"))
    for frame in range(FRAMES):
        data += b"FRAME\n" + bytes([frame * 37 % 256]) * (WIDTH * HEIGHT) + bytes([128]) * (WIDTH * HEIGHT // 2)
    return bytes(data)


@pytest.mark.parametrize("encoder", ["x264", "x265"])
def test_real_streams_cut_only_at_idr_frames(encoder: str, tmp_path: Path) -> None:
    """``i`` frames are I-frames, but not IDR: a cut there would break the frames around it."""
    binary = shutil.which(encoder)
    if binary is None:
        pytest.skip(f"{encoder} is not in PATH")
    qpfile = tmp_path / "qpfile.txt"
    qpfile.write_text(QPFILE, encoding="utf-8")
    stream = tmp_path / f"stream.{encoder}"
    # min-keyint keeps the i frames from becoming IDR frames.
    common = ["--keyint", "50", "--min-keyint", "25", "--scenecut", "0", "--qpfile", str(qpfile)]
    if encoder == "x264":
        command = [binary, "--demuxer", "y4m", *common, "--output", str(stream), "-"]
        codec = Codec.H264
    else:
        command = [binary, "--y4m", "--input", "-", "--no-open-gop", *common, "--output", str(stream)]
        codec = Codec.HEVC
    subprocess.run(command, input=_y4m(), capture_output=True, check=True)

    full = scan(stream, codec)
    assert full.frames == FRAMES
    assert full.cut is not None
    assert full.cut.frame == IDRS[-1]

    data = stream.read_bytes()
    for percent in range(5, 100, 5):
        result = _scan(tmp_path, data[: len(data) * percent // 100], codec)
        expected = max((idr for idr in IDRS if idr < result.frames), default=None)
        assert (result.cut.frame if result.cut else None) == expected, f"cut at {percent}%"

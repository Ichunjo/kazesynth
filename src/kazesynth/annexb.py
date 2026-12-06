"""Finds where a raw H.264 or HEVC stream can be cut, so an encode can continue or be patched."""

import mmap
import os
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

START_CODE = b"\x00\x00\x01"

# Non-VCL NAL types that begin a new access unit when they follow a picture (H.264 7.4.1.2.3).
H264_AU_START = frozenset({6, 7, 8, 9, *range(14, 19)})
H264_IDR = 5

# The same for HEVC (7.4.2.4.4). The suffix SEI (40) belongs to the picture before it.
HEVC_AU_START = frozenset({32, 33, 34, 35, 39, *range(41, 45), *range(48, 56)})
HEVC_IDR = frozenset({19, 20})
HEVC_IDR_W_RADL = 19
HEVC_RADL = frozenset({6, 7})

H264_PARAMETER_SETS = frozenset({7, 8})  # SPS, PPS
HEVC_PARAMETER_SETS = frozenset({32, 33, 34})  # VPS, SPS, PPS


class Codec(StrEnum):
    H264 = "h264"
    HEVC = "hevc"


class Cut(NamedTuple):
    offset: int
    """The byte where the access unit of the IDR picture starts."""
    frame: int
    """The number of pictures before it."""


class Scan(NamedTuple):
    frames: int
    """The pictures in the stream. The last one may be cut short."""
    cuts: tuple[Cut, ...]
    """The safe cuts after the first picture, in order."""

    @property
    def cut(self) -> Cut | None:
        """The last safe cut, or None."""
        return self.cuts[-1] if self.cuts else None


class _Nal(NamedTuple):
    kind: int
    vcl: bool
    first_slice: bool
    """For a VCL NAL: it is the first slice of a new picture."""
    au_start: bool
    """For a non-VCL NAL: it begins a new access unit when it follows a picture."""


def scan(path: Path, codec: Codec) -> Scan:
    """Count the pictures of a stream and find its safe cuts."""
    with path.open("rb") as file:
        if os.fstat(file.fileno()).st_size == 0:
            return Scan(0, ())  # mmap cannot map an empty file
        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            return _scan(data, codec)


def parameter_sets(path: Path, codec: Codec) -> tuple[bytes, ...]:
    """The parameter sets (SPS and PPS, and VPS for HEVC) before the first picture, without start codes."""
    kinds = H264_PARAMETER_SETS if codec is Codec.H264 else HEVC_PARAMETER_SETS
    found: list[bytes] = []

    with path.open("rb") as file:
        if os.fstat(file.fileno()).st_size == 0:
            return ()

        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            position = data.find(START_CODE)
            while position != -1:
                header = position + len(START_CODE)
                nal = _parse_h264(data, header) if codec is Codec.H264 else _parse_hevc(data, header)
                position = data.find(START_CODE, header)
                if nal is None:
                    continue
                if nal.vcl:
                    break
                if nal.kind in kinds:
                    # A NAL unit never ends with a zero byte. Zero bytes there belong to the next start code.
                    found.append(data[header : len(data) if position == -1 else position].rstrip(b"\x00"))

    return tuple(found)


def _scan(data: mmap.mmap, codec: Codec) -> Scan:
    frames = 0
    cuts: list[Cut] = []
    # An HEVC IDR that is safe only if no RADL picture follows it.
    pending: Cut | None = None
    # Where the next access unit starts, when non-VCL NALs came after the last picture.
    au_start: int | None = None

    position = data.find(START_CODE)
    while position != -1:
        # A 4-byte start code has one more zero byte. It goes with the NAL after it.
        nal_offset = position - 1 if position > 0 and data[position - 1] == 0 else position
        header = position + len(START_CODE)
        nal = _parse_h264(data, header) if codec is Codec.H264 else _parse_hevc(data, header)
        position = data.find(START_CODE, header)

        if nal is None:
            continue
        if not nal.vcl:
            if nal.au_start and au_start is None:
                au_start = nal_offset
            continue

        picture_offset = nal_offset if au_start is None else au_start
        au_start = None
        if not nal.first_slice:
            continue

        if pending is not None:
            if nal.kind not in HEVC_RADL:
                cuts.append(pending)
            pending = None

        if frames > 0:
            if codec is Codec.H264 and nal.kind == H264_IDR:
                cuts.append(Cut(picture_offset, frames))
            elif codec is Codec.HEVC and nal.kind in HEVC_IDR:
                if nal.kind == HEVC_IDR_W_RADL:
                    pending = Cut(picture_offset, frames)
                else:
                    cuts.append(Cut(picture_offset, frames))
        frames += 1

    return Scan(frames, tuple(cuts))


def _parse_h264(data: mmap.mmap, header: int) -> _Nal | None:
    if header + 1 >= len(data):
        return None
    kind = data[header] & 0x1F
    vcl = 1 <= kind <= 5
    # The slice header starts with first_mb_in_slice as ue(v). Its first bit is 1 when it is 0.
    first_slice = vcl and bool(data[header + 1] & 0x80)
    return _Nal(kind, vcl, first_slice, kind in H264_AU_START)


def _parse_hevc(data: mmap.mmap, header: int) -> _Nal | None:
    if header + 2 >= len(data):
        return None
    kind = (data[header] >> 1) & 0x3F
    layer = ((data[header] & 1) << 5) | (data[header + 1] >> 3)
    if layer != 0:
        return None  # Extra layers (alpha, multiview) belong to the base picture's access unit.
    vcl = kind < 32
    # The slice segment header starts with first_slice_segment_in_pic_flag.
    first_slice = vcl and bool(data[header + 2] & 0x80)
    return _Nal(kind, vcl, first_slice, kind in HEVC_AU_START)

"""
Encodes frame ranges of a finished video stream again, and splices them into it.

Each range grows to the safe IDR cuts around it, so every piece starts with an IDR frame
and the frames after it never refer to a frame of the piece.
"""

import re
import shutil
from bisect import bisect_right
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from kazesynth_worker.protocol import VideoNodeInfo

from . import annexb
from .annexb import Codec, Cut
from .continuation import CHUNK, copy_bytes, part_path, remove_parts, shift_zones
from .exception import TaskFailedError
from .model import FrameRange

PIECE = "patch"
"""The name of the piece files: ``<stem>.patch1<ext>``, ``<stem>.patch2<ext>``..."""
RANGE = re.compile(r"([0-9]+)(?:-([0-9]+))?")
EXAMPLE = "start-end, like 1200-1450"


class Piece(NamedTuple):
    """Frames of the stream to encode again, from one safe cut to the next one kept."""

    start: int
    """The first frame."""
    end: int
    """The frame after the last one."""
    first_byte: int
    """Where the piece starts in the old stream."""
    last_byte: int
    """Where the old stream continues after the piece."""
    target: Path
    """The file the encoder writes."""

    @property
    def frames(self) -> int:
        return self.end - self.start

    @property
    def range(self) -> FrameRange:
        return FrameRange(self.start, self.end - 1)


def parse_ranges(text: str) -> tuple[FrameRange, ...]:
    """
    Read ranges like ``1200-1450 30000-30200``, or ``1200`` for one frame.
    Spaces or commas separate them.
    """
    ranges: list[FrameRange] = []
    for item in text.replace(",", " ").split():
        match = RANGE.fullmatch(item)
        if match is None:
            raise ValueError(f"{item!r} is not a frame range. Write {EXAMPLE}")
        ranges.append(FrameRange(int(match[1]), int(match[2] or match[1])))
    check_ranges(ranges)
    return tuple(ranges)


def check_ranges(ranges: Sequence[FrameRange]) -> None:
    if not ranges:
        raise ValueError(f"Give at least one frame range: {EXAMPLE}")
    for frames in ranges:
        if not 0 <= frames.start <= frames.end:
            raise ValueError(f"The range {frames.start}-{frames.end} must have 0 <= start <= end")


def prepare(output: Path, codec: Codec, ranges: Sequence[FrameRange], total: int) -> tuple[Piece, ...]:
    """
    Find the pieces that cover ``ranges``, and delete the pieces of an older patch.
    ``total`` is the number of frames of the clip.
    """
    if not output.exists():
        raise TaskFailedError(f"{output.name} does not exist, so it cannot be patched. Retry the job instead")
    scan = annexb.scan(output, codec)
    if scan.frames != total:
        raise TaskFailedError(
            f"{output.name} has {scan.frames} frames, but the clip has {total}. "
            "A patch cannot change the number of frames"
        )
    if outside := [frames for frames in ranges if frames.end >= total]:
        raise TaskFailedError(f"The range {outside[0]} is outside the clip (0 to {total - 1})")

    # The start and the end of the stream are cuts too.
    cuts = [Cut(0, 0), *scan.cuts, Cut(output.stat().st_size, total)]
    frames_at = [cut.frame for cut in cuts]
    spans: list[tuple[Cut, Cut]] = []
    for frames in sorted(ranges):
        first = cuts[bisect_right(frames_at, frames.start) - 1]
        last = cuts[bisect_right(frames_at, frames.end)]
        if spans and first.frame <= spans[-1][1].frame:
            # Pieces that overlap or touch become one piece.
            spans[-1] = (spans[-1][0], max(spans[-1][1], last))
        else:
            spans.append((first, last))

    if spans == [(cuts[0], cuts[-1])]:
        raise TaskFailedError("The patch covers the whole clip: no IDR frame is outside it. Retry the job instead")

    remove_parts(output, name=PIECE)
    return tuple(
        Piece(first.frame, last.frame, first.offset, last.offset, part_path(output, number, PIECE))
        for number, (first, last) in enumerate(spans, start=1)
    )


def piece_node(node: VideoNodeInfo, piece: Piece) -> VideoNodeInfo:
    """The node as the encoder sees it when it encodes only ``piece``."""
    sliced = node.copy()
    sliced["num_frames"] = piece.frames
    sliced["zones"] = shift_zones(node["zones"], piece.start, piece.end)
    return sliced


def finish(output: Path, pieces: Sequence[Piece], codec: Codec) -> None:
    """
    Check the pieces, then splice them into ``output``.
    The splice writes a new file first, so a crash leaves the old files as they were.
    """
    headers = annexb.parameter_sets(output, codec)
    for piece in pieces:
        if (frames := annexb.scan(piece.target, codec).frames) != piece.frames:
            raise TaskFailedError(
                f"The piece {piece.target.name} has {frames} frames instead of {piece.frames}. "
                "Retry the job to patch again"
            )
        # x265 writes the parameter sets only at the start, so the frames after a piece use those of the piece.
        if annexb.parameter_sets(piece.target, codec) != headers:
            raise TaskFailedError(
                f"The stream headers (SPS, PPS) of {piece.target.name} differ from those of {output.name}, "
                "so the frames after it would decode wrong. Did the encoder or its settings change?"
            )

    with (joining := output.with_name(f"{output.name}.patching")).open("wb") as out, output.open("rb") as old:
        for piece in pieces:
            copy_bytes(old, out, piece.first_byte - old.tell())
            with piece.target.open("rb") as new:
                shutil.copyfileobj(new, out, CHUNK)
            old.seek(piece.last_byte)
        shutil.copyfileobj(old, out, CHUNK)

    joining.replace(output)
    remove_parts(output, name=PIECE)

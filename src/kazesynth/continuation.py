"""Continues a stopped video encode from its partial output."""

import itertools
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO, NamedTuple

from kazesynth_worker.protocol import VideoNodeInfo, Zone

from . import annexb
from .annexb import Codec
from .exception import TaskFailedError

CHUNK = 1 << 20


class Segment(NamedTuple):
    path: Path
    end: int
    """The byte where the segment is cut: the start of its last safe IDR."""


class Plan(NamedTuple):
    start: int
    """The first frame to encode."""
    segments: tuple[Segment, ...]
    """The parts that are already encoded, in order. Empty when the encode starts from frame 0."""
    target: Path
    """The file the encoder writes."""


def part_path(output: Path, number: int, name: str = "part") -> Path:
    """The file of part ``number``. A patch names its pieces ``patch``."""
    return output.with_name(f"{output.stem}.{name}{number}{output.suffix}")


def existing_parts(output: Path, name: str = "part") -> list[Path]:
    """The part files of an output, from part 1 up to the first missing number."""
    parts: list[Path] = []
    for number in itertools.count(1):
        path = part_path(output, number, name)
        if not path.exists():
            return parts
        parts.append(path)
    return parts


def remove_parts(output: Path, keep: int = 0, name: str = "part") -> None:
    """
    Delete the part files after the first ``keep``.
    The highest number goes first, so the parts left always start at 1 with no gap.
    """
    for path in reversed(existing_parts(output, name)[keep:]):
        path.unlink()


def prepare(output: Path, codec: Codec, total: int) -> Plan:
    """
    Find where the encode of ``output`` continues, and delete the parts that cannot be used.
    ``total`` is the number of frames of the clip.
    """
    segments: list[Segment] = []
    start = 0
    for path in [output, *existing_parts(output)]:
        cut = annexb.scan(path, codec).cut if path.exists() else None
        if cut is None:
            break
        segments.append(Segment(path, cut.offset))
        start += cut.frame

    if start >= total:
        raise TaskFailedError(
            f"The partial output {output.name} has {start} frames or more, but the clip has {total}. Retry the job."
        )

    # The output itself is segment 0, so part n is segment n.
    remove_parts(output, keep=max(len(segments) - 1, 0))
    target = part_path(output, len(segments)) if segments else output
    return Plan(start, tuple(segments), target)


def continued_node(node: VideoNodeInfo, start: int) -> VideoNodeInfo:
    """The node as the encoder sees it when the encode starts at frame ``start``."""
    continued = node.copy()
    continued["num_frames"] = node["num_frames"] - start
    continued["zones"] = shift_zones(node["zones"], start)
    return continued


def shift_zones(zones: Sequence[Zone], start: int, end: int | None = None) -> list[Zone]:
    """
    Keep the zones of the frames from ``start`` to ``end`` (the frame after the last one, or the end of the clip).
    Move them back by ``start`` frames and cut them to that range.
    """
    last = None if end is None else end - 1 - start
    return [
        Zone(
            start=max(zone["start"] - start, 0),
            end=zone["end"] - start if last is None else min(zone["end"] - start, last),
            option=zone["option"],
            value=zone["value"],
        )
        for zone in zones
        if zone["end"] >= start and (end is None or zone["start"] < end)
    ]


def finish(output: Path, plan: Plan, codec: Codec, total: int) -> None:
    """
    Check the new part, then join the segments and the new part into ``output``.
    The join writes a new file first, so a crash leaves the old files as they were.
    """
    if not plan.segments:
        return

    frames = annexb.scan(plan.target, codec).frames
    if frames != total - plan.start:
        raise TaskFailedError(
            f"The continued encode {plan.target.name} has {frames} frames instead of {total - plan.start}. "
            "Its files are kept. Retry the job to encode it again from the start."
        )

    with (joining := output.with_name(f"{output.name}.joining")).open("wb") as out:
        for segment in plan.segments:
            with segment.path.open("rb") as file:
                copy_bytes(file, out, segment.end)
        with plan.target.open("rb") as file:
            shutil.copyfileobj(file, out, CHUNK)

    joining.replace(output)
    remove_parts(output)


def copy_bytes(source: BinaryIO, destination: BinaryIO, count: int) -> None:
    """Copy ``count`` bytes from the current position of ``source``."""
    left = count
    while left > 0:
        chunk = source.read(min(CHUNK, left))
        if not chunk:
            raise TaskFailedError(f"{source.name} became shorter while it was joined")
        destination.write(chunk)
        left -= len(chunk)

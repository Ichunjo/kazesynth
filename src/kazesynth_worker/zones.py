from __future__ import annotations

import itertools
import math
from collections.abc import Mapping
from operator import itemgetter
from typing import TypeGuard, cast

from .exception import ZonesError
from .protocol import Zone

GLOBAL_NAME = "KAZE_ZONES"
EXAMPLE = '(start, end, {"b": 1.5}) or (start, end, {"q": 14})'


def parse(value: object, frames: Mapping[int, int]) -> dict[int, list[Zone]]:
    """
    Check the zones of a script and return them by output index.

    - ``frames`` maps each video output index to its number of frames.
    - A list applies to all video outputs.
    - A dict maps an output index to a list.
    """
    if value is None:
        return {}

    if not isinstance(value, Mapping):
        return {index: _parse_list(value, index, count) for index, count in frames.items()}

    found: dict[int, list[Zone]] = {}
    for index, zones in cast("Mapping[object, object]", value).items():
        if not _is_int(index) or index not in frames:
            raise ZonesError(f"{GLOBAL_NAME}: output {index!r} is not a video output")
        found[index] = _parse_list(zones, index, frames[index])
    return found


def _parse_list(value: object, index: int, count: int) -> list[Zone]:
    if not isinstance(value, (list, tuple)):
        raise ZonesError(f"{GLOBAL_NAME} must be a list of zones, or a dict of lists by output index")

    items = cast("list[object] | tuple[object, ...]", value)
    zones = sorted((_parse_zone(item, index, count) for item in items), key=itemgetter("start"))
    for previous, zone in itertools.pairwise(zones):
        if zone["start"] <= previous["end"]:
            raise ZonesError(
                f"{GLOBAL_NAME}, output {index}: the zones at frames {previous['start']}-{previous['end']} "
                f"and {zone['start']}-{zone['end']} overlap"
            )
    return zones


def _parse_zone(item: object, index: int, count: int) -> Zone:
    where = f"{GLOBAL_NAME}, output {index}: {item!r}"
    if not isinstance(item, (list, tuple)) or len(cast("list[object] | tuple[object, ...]", item)) != 3:
        raise ZonesError(f"{where} is not a zone. Write {EXAMPLE}")

    start, end, settings = cast("list[object] | tuple[object, ...]", item)
    if not _is_int(start) or not _is_int(end) or not 0 <= start <= end < count:
        raise ZonesError(f"{where} needs 0 <= start <= end < {count}, the number of frames")

    if not isinstance(settings, Mapping) or len(cast("Mapping[object, object]", settings)) != 1:
        raise ZonesError(f"{where} must set exactly one of b or q. Write {EXAMPLE}")

    ((option, value),) = cast("Mapping[object, object]", settings).items()
    if option == "b" and _is_number(value) and value > 0:
        return Zone(start=start, end=end, option="b", value=value)
    if option == "q" and _is_int(value) and value >= 0:
        return Zone(start=start, end=end, option="q", value=value)
    raise ZonesError(f"{where} must set b to a number above 0, or q to an integer of 0 or more")


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> TypeGuard[float]:
    return (isinstance(value, float) and math.isfinite(value)) or _is_int(value)

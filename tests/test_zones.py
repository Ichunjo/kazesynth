"""The worker checks the ``KAZE_ZONES`` variable of a script before Kazé uses it."""

from __future__ import annotations

import pytest

from kazesynth_worker.exception import ZonesError
from kazesynth_worker.protocol import Zone
from kazesynth_worker.zones import parse

# Output index -> number of frames, for the video outputs only.
FRAMES = {0: 240, 2: 100}


def test_no_zones() -> None:
    assert parse(None, FRAMES) == {}
    assert parse([], FRAMES) == {0: [], 2: []}


def test_a_list_applies_to_all_video_outputs() -> None:
    zones = [Zone(start=10, end=20, option="b", value=1.5)]
    assert parse([(10, 20, {"b": 1.5})], FRAMES) == {0: zones, 2: zones}


def test_a_dict_sets_zones_by_output() -> None:
    assert parse({2: [[0, 99, {"q": 14}]]}, FRAMES) == {2: [Zone(start=0, end=99, option="q", value=14)]}


def test_zones_are_sorted() -> None:
    found = parse({0: [(50, 60, {"b": 2}), (0, 10, {"b": 0.5})]}, FRAMES)
    assert [zone["start"] for zone in found[0]] == [0, 50]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("0,10,b=2", "must be a list"),
        ({1: []}, "output 1 is not a video output"),
        ({"0": []}, "output '0' is not a video output"),
        ([(0, 10)], "is not a zone"),
        ([(0, 10, "b=2")], "exactly one of b or q"),
        ([(0, 10, {"b": 2, "q": 3})], "exactly one of b or q"),
        ([(10, 5, {"b": 2})], "start <= end"),
        ([(-1, 5, {"b": 2})], "start <= end"),
        ([(0, 1.5, {"b": 2})], "start <= end"),
        ([(True, 5, {"b": 2})], "start <= end"),
        ([(0, 5, {"b": 0})], "above 0"),
        ([(0, 5, {"b": float("inf")})], "above 0"),
        ([(0, 5, {"q": 1.5})], "integer"),
        ([(0, 5, {"crf": 18})], "must set b"),
        ([(0, 10, {"b": 2}), (10, 20, {"b": 2})], "overlap"),
    ],
)
def test_invalid_zones(value: object, message: str) -> None:
    with pytest.raises(ZonesError, match=message):
        parse(value, FRAMES)


def test_each_output_checks_its_own_frame_count() -> None:
    assert parse({0: [(0, 239, {"b": 2})]}, FRAMES)[0][0]["end"] == 239
    with pytest.raises(ZonesError, match="output 2"):
        parse([(0, 239, {"b": 2})], FRAMES)

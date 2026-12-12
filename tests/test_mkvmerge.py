from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest

from kazesynth.adapters import mkvmerge
from kazesynth.core.model import ExtraInput, MuxSpec, TrackMeta


def test_build_args() -> None:
    spec = MuxSpec(
        output=Path("out.mkv"),
        title="Episode 01",
        extra_args=("--no-date",),
        extra_inputs=(ExtraInput(path=Path("subs.ass"), track=0, meta=TrackMeta(language="eng"), args=("--x",)),),
    )
    tracks = [
        mkvmerge.MuxTrack(Path("v.hevc"), TrackMeta(language="jpn", name="Video", default=True), Fraction(24000, 1001)),
        mkvmerge.MuxTrack(Path("a.flac"), TrackMeta(forced=False)),
    ]
    assert mkvmerge.build_args("mkvmerge", spec, tracks) == [
        "mkvmerge", "--gui-mode", "--output", "out.mkv", "--title", "Episode 01", "--no-date",
        "--language", "0:jpn", "--track-name", "0:Video", "--default-track-flag", "0:yes",
        "--default-duration", "0:24000/1001p", "v.hevc",
        "--forced-display-flag", "0:no", "a.flac",
        "--language", "0:eng", "--x", "subs.ass",
    ]  # fmt: skip


def test_build_args_with_chapters_and_attachments() -> None:
    spec = MuxSpec(output=Path("out.mkv"), extra_args=("--no-date",), chapters=Path("ch.xml"))
    args = mkvmerge.build_args("mkvmerge", spec, [], [Path("a.ttf"), Path("b.otf")])
    assert args == [
        "mkvmerge", "--gui-mode", "--output", "out.mkv", "--chapters", "ch.xml",
        "--attach-file", "a.ttf", "--attach-file", "b.otf", "--no-date",
    ]  # fmt: skip


def test_find_attachments(tmp_path: Path) -> None:
    fonts = tmp_path / "Show [BD]" / "fonts"
    fonts.mkdir(parents=True)
    for name in ("b.ttf", "a.ttf", "c.otf"):
        (fonts / name).write_bytes(b"")
    (fonts / "sub.ttf").mkdir()
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(b"")

    # Brackets in a folder name are not a pattern. Folders are left out. A file found twice is attached once.
    found = mkvmerge.find_attachments([fonts / "*.ttf", cover, fonts / "a.ttf", fonts / "?.otf"])
    assert found == [fonts / "a.ttf", fonts / "b.ttf", cover, fonts / "c.otf"]
    assert mkvmerge.find_attachments([]) == []

    for entry in (fonts / "*.woff", tmp_path / "missing.jpg", fonts):
        with pytest.raises(ValueError, match="no attachment file found"):
            mkvmerge.find_attachments([entry])


def test_parse_lines() -> None:
    assert mkvmerge.parse_progress("#GUI#progress 54%") == 54
    assert mkvmerge.parse_progress("#GUI#error something") is None
    assert (
        mkvmerge.clean_message("#GUI#error The file 'x' could not be opened")
        == "error: The file 'x' could not be opened"
    )
    assert mkvmerge.clean_message("#GUI#warning odd") == "warning: odd"
    assert mkvmerge.clean_message("Multiplexing took 0 seconds.") == "Multiplexing took 0 seconds."

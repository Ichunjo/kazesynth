"""Unit tests for the TUI helpers that do not need a running app."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from textual.app import App

from kazesynth.adapters import EncoderProgress
from kazesynth.config.presets import load_presets, save_preset
from kazesynth.config.settings import Settings
from kazesynth.config.toml_io import TomlValue, dump_toml
from kazesynth.core.events import JobChanged, MuxProgress, Progress, TaskChanged, TaskOutput
from kazesynth.core.exception import ConfigError
from kazesynth.core.model import EncoderSettings, OnDone, OnFailure, State
from kazesynth.ipc.live import LiveState
from kazesynth.ui.base import (
    PathSuggester,
    join_args,
    parse_key_values,
    progress_bar,
    split_args,
    theme_color,
    unquote,
)


def test_dump_toml_round_trip() -> None:
    data: dict[str, TomlValue] = {
        "path": 'C:\\Program Files\\x265 "mod"\\x265.exe',
        "count": 3,
        "ratio": 0.5,
        "flag": True,
        "args": ["--qpfile", "D:\\q files\\a.txt", "é"],
        "options": {"preset": "slow", "no-sao": True, "crf": 15.5, "odd key": "x"},
    }
    assert tomllib.loads(dump_toml(data)) == data


def test_dump_toml_rejects_nan() -> None:
    with pytest.raises(ConfigError):
        dump_toml({"x": float("nan")})


def test_settings_and_presets_round_trip(tmp_path: Path) -> None:
    settings = Settings(
        default_python=Path("C:/vs/python.exe"),
        on_failure=OnFailure.CONTINUE,
        on_done=OnDone.PAUSED,
        max_parallel_jobs=2,
        tools={"x265": "D:\\tools\\x265.exe"},
        theme="nord",
    )
    settings.save(tmp_path / "settings.toml")
    assert Settings.load(tmp_path / "settings.toml") == settings

    preset = EncoderSettings("x265", binary="D:\\x265.exe", options={"crf": 15, "no-sao": True}, extra_args=("-x",))
    save_preset(tmp_path / "presets", "slow", preset)
    assert load_presets(tmp_path / "presets") == {"slow": preset}


def test_preset_names_are_safe(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Preset names"):
        save_preset(tmp_path, "../evil", EncoderSettings("x265"))


def test_parse_key_values() -> None:
    text = "preset=slow\n\n  no-sao  \nqpfile = C:\\a b\\q.txt\nempty=\n"
    assert parse_key_values(text, bare_true=True) == {
        "preset": "slow",
        "no-sao": True,
        "qpfile": "C:\\a b\\q.txt",
        "empty": "",
    }
    with pytest.raises(ValueError, match="line 1"):
        parse_key_values("flag", bare_true=False)
    with pytest.raises(ValueError, match="missing name"):
        parse_key_values("=x", bare_true=True)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('  "C:\\a b\\x265.exe"  ', "C:\\a b\\x265.exe"),
        ("'/opt/my tools/x265'", "/opt/my tools/x265"),
        ("C:\\a b\\x265.exe", "C:\\a b\\x265.exe"),
        ("\"x265'", "\"x265'"),
        ('"', '"'),
        ('""', ""),
        ("", ""),
    ],
)
def test_unquote(text: str, expected: str) -> None:
    assert unquote(text) == expected


def test_split_args() -> None:
    assert split_args("  a \n\n b\n") == ("a", "b")
    assert split_args("--asm avx512 --no-sao") == ("--asm", "avx512", "--no-sao")
    # Backslashes stay, quotes keep spaces, and # is not a comment.
    assert split_args("--qpfile \"C:\\my files\\q.txt\" --zones '0,10,b=1.2' #x") == (
        "--qpfile",
        "C:\\my files\\q.txt",
        "--zones",
        "0,10,b=1.2",
        "#x",
    )
    with pytest.raises(ValueError, match="quotation"):
        split_args('--qpfile "q.txt')


@pytest.mark.parametrize("arg", ["--crf", "C:\\a b\\q.txt", "it's", 'say "hi"', "both ' and \" ", ""])
def test_join_args_round_trips(arg: str) -> None:
    args = ("--x", arg, "C:\\dir\\")
    assert split_args(join_args(args)) == args


async def test_path_suggester(tmp_path: Path) -> None:
    (tmp_path / "episode01.vpy").touch()
    (tmp_path / "episode01.txt").touch()
    (tmp_path / "encodes").mkdir()
    suggester = PathSuggester(frozenset({".vpy"}))

    base = str(tmp_path) + "\\" if "\\" in str(tmp_path) else str(tmp_path) + "/"
    assert await suggester.get_suggestion(base + "epi") == base + "episode01.vpy"
    assert await suggester.get_suggestion(base + "enc") == base + "encodes" + ("\\" if "\\" in base else "/")
    assert await suggester.get_suggestion(base + "zzz") is None
    assert await suggester.get_suggestion("") is None


def test_live_state() -> None:
    live = LiveState()
    live.apply(JobChanged(1, State.RUNNING))
    live.apply(TaskChanged(1, 0, State.RUNNING))
    encoder = EncoderProgress(frame=40, total=100, fps=10.0, bitrate_kbps=1500.0, eta="0:00:06")
    live.apply(TaskOutput(1, 0, Progress(frame=50, total=100, fps=12.5, encoder=encoder)))

    progress = live.get(1)
    assert progress is not None
    assert progress.percent == pytest.approx(50.0)
    assert progress.text() == " 50.0% · 50/100 · 12.50 fps · 1500 kb/s · eta 0:00:04", "Kazé's ETA, not the encoder's"
    assert progress.text(paused=True) == " 50.0% · 50/100 · 1500 kb/s", "speed and ETA are stale while paused"

    live.apply(TaskOutput(1, 1, MuxProgress(30)))
    progress = live.get(1)
    assert progress is not None
    assert (progress.index, progress.text()) == (1, "mux 30%")

    live.apply(JobChanged(1, State.DONE))
    assert live.get(1) is None


def test_live_state_before_the_first_progress() -> None:
    live = LiveState()
    live.apply(JobChanged(1, State.RUNNING))
    assert live.is_loading(1), "the job probes its script before its first task"
    assert live.get(1) is None

    live.apply(TaskChanged(1, 0, State.RUNNING))
    assert not live.is_loading(1)
    progress = live.get(1)
    assert progress is not None
    assert (progress.started, progress.percent, progress.text()) == (False, 0.0, "starting…")

    live.apply(TaskOutput(1, 0, Progress(frame=0, total=100, fps=0.0, encoder=None)))
    assert progress.started
    assert progress.text().startswith("  0.0% · 0/100")

    live.apply(TaskChanged(1, 1, State.RUNNING))
    live.apply(TaskOutput(1, 1, MuxProgress(0)))
    progress = live.get(1)
    assert progress is not None
    assert progress.text() == "mux 0%"

    live.apply(JobChanged(2, State.RUNNING))
    live.apply(JobChanged(1, State.DONE))
    assert not live.is_loading(1)
    live.clear()
    assert not live.is_loading(2), "after a lost connection, the state comes again with the events"


def test_progress_bar_fills_in_half_cells_and_turns_green_when_full() -> None:
    app = App[None]()
    # The shape alone shows the progress: a table's cursor row paints all cells one color.
    assert progress_bar(app, 0.0, 10).plain == "─" * 10
    assert progress_bar(app, 0.25, 10).plain == "━━╾" + "─" * 7
    assert all(len(progress_bar(app, n / 100, 12)) == 12 for n in range(-10, 111))

    primary, success = theme_color(app, "$primary"), theme_color(app, "$success")
    half = progress_bar(app, 0.5, 4)
    assert [(span.end - span.start, str(span.style)) for span in half.spans[:1]] == [(2, primary)]
    full = progress_bar(app, 1.5, 4)  # more than 1 is drawn as full
    assert full.plain == "━━━━"
    assert str(full.spans[0].style) == success

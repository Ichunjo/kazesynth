from __future__ import annotations

import re
from pathlib import Path

import pytest

from kazesynth.adapters import ADAPTERS, EncoderProgress, OptionKind, flag, options_to_args
from kazesynth.adapters.x26x import MATRIX, PRIMARIES, TRANSFER
from kazesynth_worker.protocol import AudioNodeInfo, VideoNodeInfo, VideoProps, Zone

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _lines(name: str) -> list[str]:
    text = (FIXTURES_DIR / "stderr" / name).read_text(encoding="utf-8")
    return [line for line in re.split(r"[\r\n]", text) if line.strip()]


def test_options_to_args() -> None:
    options = {"preset": "slow", "crf": 18, "no-sao": True, "tune": None, "aq-mode": False, "-x": "1"}
    assert options_to_args(options) == ["--preset", "slow", "--crf", "18", "--no-sao", "-x", "1"]


def test_known_bool_options_send_their_real_flags() -> None:
    known = (
        flag("cutree", True, ""),
        flag("mbtree", True, "", true_flag=False),
        flag("open-gop", False, "", false_flag=False),
    )
    assert options_to_args({"cutree": False, "mbtree": False, "open-gop": False}, known) == [
        "--no-cutree",
        "--no-mbtree",
    ]
    assert options_to_args({"cutree": True, "mbtree": True, "open-gop": True}, known) == ["--cutree", "--open-gop"]
    # A value that is not a bool, from a hand-edited file, is passed on as it is.
    assert options_to_args({"cutree": "1"}, known) == ["--cutree", "1"]


def _video(
    frames: int,
    bits: int | None = None,
    props: VideoProps | None = None,
    zones: list[Zone] | None = None,
) -> VideoNodeInfo:
    """A probed video node. By default it has no bit depth, no props and no zones, so no flags are added."""
    return VideoNodeInfo(
        index=0,
        kind="video",
        width=1920,
        height=1080,
        format=None,
        bits=bits,
        fps_num=24000,
        fps_den=1001,
        num_frames=frames,
        has_alpha=False,
        y4m_problem=None,
        props=props or {},
        zones=zones or [],
    )


def _audio(frames: int) -> AudioNodeInfo:
    return AudioNodeInfo(
        index=1,
        kind="audio",
        sample_rate=48000,
        channels=2,
        channel_layout=3,
        bits=24,
        sample_type="integer",
        num_samples=frames * 3072,
        num_frames=frames,
    )


def test_x26x_bools_in_build_args() -> None:
    x265 = ADAPTERS["x265"].build_args("x265", Path("o.hevc"), _video(1), options={"cutree": False}, extra_args=[])
    assert "--no-cutree" in x265
    x264 = ADAPTERS["x264"].build_args(
        "x264", Path("o.264"), _video(1), options={"mbtree": True, "open-gop": False}, extra_args=[]
    )
    assert x264 == ["x264", "--demuxer", "y4m", "--frames", "1", "--output", "o.264", "-"]


def test_x265_keyint_accepts_seconds() -> None:
    # x265 4.4 reads keyint and min-keyint in seconds when the value has an s suffix.
    args = ADAPTERS["x265"].build_args(
        "x265", Path("o.hevc"), _video(240), options={"keyint": "2.5s", "min-keyint": "0.5s"}, extra_args=[]
    )
    assert args[args.index("--keyint") + 1] == "2.5s"
    assert args[args.index("--min-keyint") + 1] == "0.5s"
    # Frames and infinite still work.
    args = ADAPTERS["x265"].build_args("x265", Path("o.hevc"), _video(240), options={"keyint": "-1"}, extra_args=[])
    assert args[args.index("--keyint") + 1] == "-1"
    args = ADAPTERS["x265"].build_args("x265", Path("o.hevc"), _video(240), options={"keyint": 240}, extra_args=[])
    assert args[args.index("--keyint") + 1] == "240"


def test_template_puts_the_value_in_the_flag() -> None:
    flac = ADAPTERS["flac"].build_args(
        "flac", Path("a.flac"), _audio(1), options={"compression-level": 5}, extra_args=[]
    )
    assert "--compression-level-5" in flac
    opus = ADAPTERS["opusenc"].build_args(
        "opusenc", Path("a.opus"), _audio(1), options={"bitrate-mode": "cvbr"}, extra_args=[]
    )
    assert opus == ["opusenc", "--ignorelength", "--cvbr", "-", "a.opus"]


_KIND_TYPES = {OptionKind.BOOL: (bool,), OptionKind.INT: (int,), OptionKind.FLOAT: (float,), OptionKind.TEXT: (str,)}


@pytest.mark.parametrize("tool", sorted(ADAPTERS))
def test_known_options_are_consistent(tool: str) -> None:
    known = ADAPTERS[tool].known_options
    assert len({spec.name for spec in known}) == len(known)
    for spec in known:
        values = [spec.default, *(value for value, _label in spec.choices)]
        for value in values:
            if value is not None:
                assert type(value) in _KIND_TYPES[spec.kind], (spec.name, value)
        assert bool(spec.true_args or spec.false_args) == (spec.kind is OptionKind.BOOL), spec.name


@pytest.mark.parametrize("tool", ["x265", "x264"])
def test_x26x_progress_from_real_stderr(tool: str) -> None:
    adapter = ADAPTERS[tool]
    progress = [p for line in _lines(f"{tool}.txt") if (p := adapter.parse_line(line)) is not None]
    assert len(progress) >= 2
    assert progress[0].frame == 1
    assert all(p.total == 240 for p in progress)
    assert all(p.eta is not None for p in progress)
    # Info lines and the final summary are not progress.
    assert adapter.parse_line(f"{tool} [info]: frame I:      1, Avg QP:24.43  kb/s: 222.50") is None
    assert adapter.parse_line("encoded 240 frames in 0.29s (821.92 fps), 91.02 kb/s, Avg QP:26.70") is None


def test_x265_progress_values() -> None:
    progress = ADAPTERS["x265"].parse_line("[90.8%] 218/240 frames, 573.68 fps, 90.97 kb/s, eta 0:00:00  ")
    assert progress == EncoderProgress(frame=218, total=240, fps=573.68, bitrate_kbps=90.97, eta="0:00:00")


def test_x265_progress_without_total() -> None:
    progress = ADAPTERS["x265"].parse_line("1234 frames: 45.67 fps, 1500.25 kb/s")
    assert progress == EncoderProgress(frame=1234, total=None, fps=45.67, bitrate_kbps=1500.25, eta=None)


def test_flac_has_no_progress() -> None:
    assert all(ADAPTERS["flac"].parse_line(line) is None for line in _lines("flac.txt"))


def test_build_args() -> None:
    out = Path("out.hevc")
    assert ADAPTERS["x265"].build_args("x265", out, _video(240), options={"crf": 18}, extra_args=["--no-sao"]) == [
        "x265",
        "--y4m",
        "--input",
        "-",
        "--frames",
        "240",
        "--crf",
        "18",
        "--no-sao",
        "--output",
        "out.hevc",
    ]
    assert ADAPTERS["x264"].build_args("x264", Path("o.264"), _video(10), options={}, extra_args=[]) == [
        "x264",
        "--demuxer",
        "y4m",
        "--frames",
        "10",
        "--output",
        "o.264",
        "-",
    ]
    assert ADAPTERS["flac"].build_args(
        "flac", Path("a.flac"), _audio(79), options={"compression-level-8": True}, extra_args=[]
    ) == [
        "flac",
        "--silent",
        "--force",
        "--compression-level-8",
        "--output-name",
        "a.flac",
        "-",
    ]


BT709 = VideoProps(matrix=1, transfer=1, primaries=1, range=0, chroma_location=0, sar_num=1, sar_den=1)


def _clip_flags(
    tool: str,
    node: VideoNodeInfo | AudioNodeInfo,
    options: dict[str, str | None] | None = None,
    extra_args: list[str] | None = None,
) -> list[str]:
    """The arguments between ``--frames N`` and the output, with no user options."""
    args = ADAPTERS[tool].build_args(tool, Path("out"), node, options=options or {}, extra_args=extra_args or [])
    start = args.index("--frames") + 2
    end = args.index("--output")
    return args[start:end]


def test_x265_clip_flags() -> None:
    assert _clip_flags("x265", _video(240, 10, BT709)) == [
        "--output-depth", "10",
        "--colormatrix", "bt709",
        "--transfer", "bt709",
        "--colorprim", "bt709",
        "--range", "limited",
        "--chromaloc", "0",
        "--sar", "1:1",
    ]  # fmt: skip


def test_x264_clip_flags() -> None:
    assert _clip_flags("x264", _video(240, 10, BT709)) == [
        "--output-depth", "10",
        "--colormatrix", "bt709",
        "--transfer", "bt709",
        "--colorprim", "bt709",
        "--range", "tv",
        "--input-range", "tv",
        "--chromaloc", "0",
        "--sar", "1:1",
    ]  # fmt: skip


def test_names_follow_each_encoder() -> None:
    props = VideoProps(matrix=0, transfer=16, primaries=9, range=1, chroma_location=2, sar_num=32, sar_den=27)
    x265 = _clip_flags("x265", _video(1, 12, props))
    assert x265[x265.index("--colormatrix") + 1] == "gbr", "x265 only knows lower-case names"
    assert x265[x265.index("--range") + 1] == "full"
    assert x265[x265.index("--sar") + 1] == "32:27"
    x264 = _clip_flags("x264", _video(1, 8, props))
    assert x264[x264.index("--colormatrix") + 1] == "GBR"
    assert x264[x264.index("--range") + 1] == "pc"
    assert x264[x264.index("--input-range") + 1] == "pc"
    assert x264[x264.index("--transfer") + 1] == "smpte2084"
    assert x264[x264.index("--colorprim") + 1] == "bt2020"
    assert x264[x264.index("--chromaloc") + 1] == "2"


@pytest.mark.parametrize("tool", ["x265", "x264"])
def test_unknown_props_send_nothing(tool: str) -> None:
    unspecified = VideoProps(matrix=2, transfer=2, primaries=2, range=5, chroma_location=6, sar_num=0, sar_den=1)
    assert _clip_flags(tool, _video(1, 10, unspecified)) == ["--output-depth", "10"]
    assert _clip_flags(tool, _video(1, None, {})) == [], "a variable format has no bit depth"
    assert _clip_flags(tool, _audio(1)) == [], "the encode command does not check the node kind"
    # Kazé never guesses: 2 means unspecified in all three tables.
    assert all(2 not in table for table in (MATRIX, TRANSFER, PRIMARIES))


def test_user_options_win() -> None:
    node = _video(1, 10, BT709)
    flags = _clip_flags("x265", node, options={"colormatrix": "bt470bg", "output-depth": None})
    assert flags.count("--colormatrix") == 1, "only the user's value is sent"
    assert flags[flags.index("--colormatrix") + 1] == "bt470bg"
    assert "--output-depth" in flags, "an option set to None sends nothing, so it does not count"


def test_user_extra_args_win() -> None:
    node = _video(1, 10, BT709)
    flags = _clip_flags("x265", node, extra_args=["--transfer=smpte170m", "-D", "8", "--sar", "4:3"])
    assert "--transfer" not in flags
    assert "--output-depth" not in flags, "-D is the short form of --output-depth"
    assert flags.count("--sar") == 1


def test_x264_user_input_range_also_drops_the_auto_range() -> None:
    node = _video(1, 8, BT709)
    flags = _clip_flags("x264", node, extra_args=["--input-range", "pc"])
    assert "--range" not in flags, "the output range must follow the user's input range"
    assert flags.count("--input-range") == 1
    # A user --range alone keeps the auto --input-range: x264 then converts, as asked.
    flags = _clip_flags("x264", node, options={"range": "pc"})
    assert flags[flags.index("--input-range") + 1] == "tv"


ZONES = [
    Zone(start=0, end=99, option="b", value=1.5),
    Zone(start=200, end=239, option="q", value=14),
]


@pytest.mark.parametrize("tool", ["x265", "x264"])
def test_zones_are_sent(tool: str) -> None:
    assert _clip_flags(tool, _video(240, zones=ZONES)) == ["--zones", "0,99,b=1.5/200,239,q=14"]


@pytest.mark.parametrize("tool", ["x265", "x264"])
def test_user_zones_win(tool: str) -> None:
    flags = _clip_flags(tool, _video(240, zones=ZONES), extra_args=["--zones=10,20,b=2"])
    assert flags == ["--zones=10,20,b=2"], "only the user's zones are sent"
    flags = _clip_flags(tool, _video(240, zones=ZONES), options={"zones": "10,20,b=2"})
    assert flags == ["--zones", "10,20,b=2"], "only the user's zones are sent"


def test_continue_needs_closed_gops_and_no_frame_numbered_flags() -> None:
    x264, x265 = ADAPTERS["x264"], ADAPTERS["x265"]
    assert x264.continue_problem({"crf": 18}, []) is None, "x264 uses closed GOPs by default"
    assert x264.continue_problem({"open-gop": True}, []) is not None
    assert x264.continue_problem({}, ["--qpfile", "q.txt", "--pass", "2"]) == "it uses --pass, --qpfile"
    assert x265.continue_problem({"open-gop": False}, []) is None
    assert x265.continue_problem({}, []) is not None, "x265 uses open GOPs by default"
    assert x265.continue_problem({"open-gop": False}, ["--open-gop"]) is not None, "the last flag wins"
    assert x265.continue_problem({}, ["--no-open-gop", "--zones=0,100,b=0.5"]) == "it uses --zones"
    assert ADAPTERS["flac"].continue_problem({}, []) == "flac encodes cannot continue"

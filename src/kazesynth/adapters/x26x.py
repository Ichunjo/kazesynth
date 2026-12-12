from collections.abc import Mapping, Sequence
from typing import ClassVar, override

from kazesynth_worker.protocol import NodeInfo, VideoNodeInfo

from ..core import EncoderProgress
from .base import Adapter, OptionValue, parse_x26x_progress

# H.273 code -> name, as x264 spells it. x265 wants the same names in lower case.
# Code 2 (unspecified) and the reserved codes are missing on purpose.
MATRIX = {
    0: "GBR",
    1: "bt709",
    4: "fcc",
    5: "bt470bg",
    6: "smpte170m",
    7: "smpte240m",
    8: "YCgCo",
    9: "bt2020nc",
    10: "bt2020c",
    11: "smpte2085",
    12: "chroma-derived-nc",
    13: "chroma-derived-c",
    14: "ICtCp",
}
TRANSFER = {
    1: "bt709",
    4: "bt470m",
    5: "bt470bg",
    6: "smpte170m",
    7: "smpte240m",
    8: "linear",
    9: "log100",
    10: "log316",
    11: "iec61966-2-4",
    12: "bt1361e",
    13: "iec61966-2-1",
    14: "bt2020-10",
    15: "bt2020-12",
    16: "smpte2084",
    17: "smpte428",
    18: "arib-std-b67",
}
PRIMARIES = {
    1: "bt709",
    4: "bt470m",
    5: "bt470bg",
    6: "smpte170m",
    7: "smpte240m",
    8: "film",
    9: "bt2020",
    10: "smpte428",
    11: "smpte431",
    12: "smpte432",
}
# _Range: 0 is limited, 1 is full.
RANGE_X264 = {0: "tv", 1: "pc"}
RANGE_X265 = {0: "limited", 1: "full"}
CHROMA_LOCATIONS = range(6)

# Short flags that mean the same as a long one.
ALIASES = {"-D": "--output-depth"}

# Flags that keep an encode from continuing or being patched:
CONTINUE_BLOCKERS = frozenset({"--qpfile", "--zones", "--pass", "--stats", "--seek", "--frames"})
X264_CONTINUE_BLOCKERS = CONTINUE_BLOCKERS | {"-p", "--tcfile-in"}
X265_CONTINUE_BLOCKERS = CONTINUE_BLOCKERS | {
    "-f",
    "--zonefile",
    "--dhdr10-info",
    "--dolby-vision-rpu",
    "--analysis-load",
    "--analysis-save",
    "--field",
    "--interlace",
}


class X26xAdapter(Adapter):
    """What x264 and x265 share: the same progress lines, and probe flags before the user's options."""

    x265: ClassVar[bool]

    @override
    def probe_args(
        self,
        node: NodeInfo,
        options: Mapping[str, OptionValue],
        extra_args: Sequence[str],
    ) -> list[str]:
        # Before the user's flags: if one slips through, the user's flag still comes last and wins.
        return ["--frames", str(node["num_frames"]), *clip_args(node, options, extra_args, x265=self.x265)]

    @override
    def parse_line(self, line: str) -> EncoderProgress | None:
        return parse_x26x_progress(line)

    @override
    def continue_problem(self, options: Mapping[str, OptionValue], extra_args: Sequence[str]) -> str | None:
        return continue_blocker(options, extra_args, x265=self.x265)


def clip_args(
    node: NodeInfo,
    options: Mapping[str, OptionValue],
    extra_args: Sequence[str],
    *,
    x265: bool,
) -> list[str]:
    """The flags that come from the probe (clip props and zones), without the flags the user already sets."""
    if node["kind"] != "video":
        return []

    user = user_flags(options, extra_args)
    if not x265 and "--input-range" in user:
        # The user says what the input range really is. The output range must follow it,
        # or x264 converts the picture to the range of the clip props.
        user.add("--range")

    args: list[str] = []
    for flag, value in _clip_flags(node, x265=x265):
        if flag not in user:
            args += [flag, value]
    return args


def continue_blocker(options: Mapping[str, OptionValue], extra_args: Sequence[str], *, x265: bool) -> str | None:
    """Why an x264 or x265 encode with these settings cannot continue or be patched, or None if it can."""
    blocked = sorted(user_flags(options, extra_args) & (X265_CONTINUE_BLOCKERS if x265 else X264_CONTINUE_BLOCKERS))
    if blocked:
        return f"it uses {', '.join(blocked)}"
    # x265 uses open GOPs unless told not to. x264 does not.
    open_gop = options.get("open-gop")
    for arg in extra_args:
        if arg in {"--open-gop", "--no-open-gop"}:
            open_gop = arg == "--open-gop"

    if open_gop or (x265 and open_gop is None):
        return "it uses open GOPs, so the stream has no IDR frame to cut at"

    return None


def user_flags(options: Mapping[str, OptionValue], extra_args: Sequence[str]) -> set[str]:
    """
    The flags the user sets, as ``--name``. Aliases count as their long flag.
    """
    flags = {
        key if key.startswith("-") else f"--{key}"
        for key, value in options.items()
        if value is not None and value is not False
    }
    flags.update(arg.partition("=")[0] for arg in extra_args if arg.startswith("-"))
    return {ALIASES.get(flag, flag) for flag in flags}


def _clip_flags(node: VideoNodeInfo, *, x265: bool) -> list[tuple[str, str]]:
    props = node["props"]
    flags: list[tuple[str, str]] = []

    if node["bits"] is not None:
        flags.append(("--output-depth", str(node["bits"])))

    for flag, table, code in (
        ("--colormatrix", MATRIX, props.get("matrix")),
        ("--transfer", TRANSFER, props.get("transfer")),
        ("--colorprim", PRIMARIES, props.get("primaries")),
    ):
        name = _lookup(table, code)
        if name is not None:
            flags.append((flag, name.lower() if x265 else name))

    color_range = _lookup(RANGE_X265 if x265 else RANGE_X264, props.get("range"))
    if color_range is not None:
        flags.append(("--range", color_range))
        if not x265:
            # x264 converts the picture when --range differs from the input range it assumes.
            # This flag only describes the input, so it is always true.
            flags.append(("--input-range", color_range))

    chroma_location = props.get("chroma_location")
    if chroma_location in CHROMA_LOCATIONS:
        flags.append(("--chromaloc", str(chroma_location)))

    sar_num, sar_den = props.get("sar_num", 0), props.get("sar_den", 0)
    if sar_num > 0 and sar_den > 0:
        flags.append(("--sar", f"{sar_num}:{sar_den}"))

    if node["zones"]:
        zones = "/".join(f"{zone['start']},{zone['end']},{zone['option']}={zone['value']}" for zone in node["zones"])
        flags.append(("--zones", zones))

    return flags


def _lookup(table: Mapping[int, str], code: int | None) -> str | None:
    return None if code is None else table.get(code)

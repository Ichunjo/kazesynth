from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import override

from kazesynth_worker.protocol import NodeInfo, OutputFormat

from ..core.annexb import Codec
from .base import (
    X26X_PRESETS,
    Adapter,
    EncoderProgress,
    OptionKind,
    OptionSpec,
    OptionValue,
    flag,
    options_to_args,
    parse_x26x_progress,
)
from .x26x import clip_args, continue_blocker


class X264(Adapter):
    name = "x264"
    input_format = OutputFormat.Y4M
    default_binary = "x264"
    extension = ".264"
    stream = Codec.H264
    # x264 has only one form of some bool flags: --no-mbtree, --no-dct-decimate, --open-gop.
    # Sorted like `x264 --fullhelp`: presets, frame-type, ratecontrol, analysis, input/output.
    known_options = (
        OptionSpec("preset", OptionKind.TEXT, "placebo", "Speed against compression", X26X_PRESETS),
        # Frame-type
        # Text, because x264 also takes "infinite".
        OptionSpec("keyint", OptionKind.TEXT, None, "Maximum GOP size", (("infinite", ""),)),
        OptionSpec("min-keyint", OptionKind.INT, None, "Minimum GOP size"),
        OptionSpec("bframes", OptionKind.INT, 16, "Maximum consecutive B-frames (0 to 16)"),
        flag("open-gop", False, "Open GOPs", false_flag=False),
        OptionSpec("ref", OptionKind.INT, 16, "Reference frames (1 to 16)"),
        OptionSpec("deblock", OptionKind.TEXT, "-1:-1", "Deblocking filter, as alpha:beta"),
        # Ratecontrol
        OptionSpec("crf", OptionKind.FLOAT, 12.0, "Constant quality. Lower is better and bigger"),
        OptionSpec("rc-lookahead", OptionKind.INT, 250, "Frames to look ahead for frame types"),
        OptionSpec(
            "aq-mode",
            OptionKind.INT,
            3,
            "Adaptive quantization mode",
            ((0, "off"), (1, "variance"), (2, "auto-variance"), (3, "auto-variance, dark scene bias")),
        ),
        OptionSpec("aq-strength", OptionKind.FLOAT, 0.8, "Adaptive quantization strength"),
        flag("mbtree", False, "Macroblock-tree rate control", true_flag=False),
        OptionSpec("qcomp", OptionKind.FLOAT, 0.7, "QP curve compression"),
        # Analysis
        OptionSpec(
            "me",
            OptionKind.TEXT,
            "umh",
            "Motion search method",
            (("dia", ""), ("hex", ""), ("umh", ""), ("esa", ""), ("tesa", "")),
        ),
        OptionSpec("merange", OptionKind.INT, 32, "Motion search range"),
        OptionSpec("subme", OptionKind.INT, 11, "Sub-pixel motion refinement (0 to 11)"),
        OptionSpec("psy-rd", OptionKind.TEXT, "1.0:0.0", "Psycho-visual strength, as rd:trellis"),
        OptionSpec(
            "trellis",
            OptionKind.INT,
            None,
            "Trellis quantization",
            ((0, "off"), (1, "final macroblock only"), (2, "all mode decisions")),
        ),
        flag("dct-decimate", False, "Drop small DCT coefficients in P-frames", true_flag=False),
        # Input/Output
        OptionSpec("threads", OptionKind.INT, 6, "Encoder threads"),
    )

    def build_args(
        self,
        binary: str,
        output: Path,
        node: NodeInfo,
        *,
        options: Mapping[str, OptionValue],
        extra_args: Sequence[str],
    ) -> list[str]:
        return [
            binary,
            "--demuxer",
            "y4m",
            "--frames",
            str(node["num_frames"]),
            # Before the user's flags: if one slips through, the user's flag still comes last and wins.
            *clip_args(node, options, extra_args, x265=False),
            *options_to_args(options, self.known_options),
            *extra_args,
            "--output",
            str(output),
            "-",
        ]

    @override
    def parse_line(self, line: str) -> EncoderProgress | None:
        return parse_x26x_progress(line)

    @override
    def continue_problem(self, options: Mapping[str, OptionValue], extra_args: Sequence[str]) -> str | None:
        return continue_blocker(options, extra_args, x265=False)

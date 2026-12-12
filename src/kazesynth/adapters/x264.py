from kazesynth_worker.protocol import OutputFormat

from ..core import Codec
from .base import OUTPUT, X26X_PRESETS, OptionKind, OptionSpec, flag
from .x26x import X26xAdapter


class X264(X26xAdapter):
    name = "x264"
    input_format = OutputFormat.Y4M
    default_binary = "x264"
    extension = ".264"
    stream = Codec.H264
    x265 = False
    lead_args = ("--demuxer", "y4m")
    tail_args = ("--output", OUTPUT, "-")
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

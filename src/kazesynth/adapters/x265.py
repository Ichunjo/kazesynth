from kazesynth_worker.protocol import OutputFormat

from ..core import Codec
from .base import OUTPUT, X26X_PRESETS, OptionKind, OptionSpec, flag
from .x26x import X26xAdapter


class X265(X26xAdapter):
    name = "x265"
    input_format = OutputFormat.Y4M
    default_binary = "x265"
    extension = ".hevc"
    stream = Codec.HEVC
    x265 = True
    lead_args = ("--y4m", "--input", "-")
    tail_args = ("--output", OUTPUT)
    # x265 presets change most of these. So every bool sends --name or --no-name.
    known_options = (
        OptionSpec("preset", OptionKind.TEXT, "veryslow", "Speed against compression", X26X_PRESETS),
        # Quad-Tree
        OptionSpec("tu-intra-depth", OptionKind.INT, 2, "Maximum TU depth for intra CUs (1 to 4)"),
        OptionSpec("tu-inter-depth", OptionKind.INT, 2, "Maximum TU depth for inter CUs (1 to 4)"),
        # Analysis
        OptionSpec("rd", OptionKind.INT, 4, "Rate-distortion optimization level (1 to 6)"),
        OptionSpec("psy-rd", OptionKind.FLOAT, 2.0, "Psycho-visual rate-distortion strength"),
        OptionSpec("psy-rdoq", OptionKind.FLOAT, 1.5, "Psycho-visual strength in RDO quantization"),
        OptionSpec("rskip", OptionKind.INT, 0, "Recursion skip", ((0, "off"), (1, "RD level"), (2, "edge density"))),
        # Coding tools
        flag("weightb", True, "Weighted prediction in B-frames"),
        flag("tskip", True, "Transform skip for 4x4 TUs"),
        # Temporal/motion
        OptionSpec("ref", OptionKind.INT, 4, "Reference frames (1 to 16)"),
        OptionSpec(
            "me",
            OptionKind.INT,
            3,
            "Motion search method",
            ((0, "dia"), (1, "hex"), (2, "umh"), (3, "star"), (4, "sea"), (5, "full")),
        ),
        OptionSpec("subme", OptionKind.INT, 5, "Sub-pixel motion refinement (0 to 7)"),
        flag("rect", True, "Rectangular motion partitions"),
        flag("amp", False, "Asymmetric motion partitions (needs rect)"),
        flag("mcstf", False, "GOP-based temporal filter on the source"),
        # Spatial/intra
        flag("strong-intra-smoothing", False, "Enable strong intra smoothing for 32x32 blocks"),
        flag("b-intra", True, "Intra modes in B-frames"),
        # Slice decision
        flag("open-gop", False, "Open GOPs"),
        # Text, because x265 4.4 also takes seconds, with an s suffix: 2.5s.
        OptionSpec(
            "keyint",
            OptionKind.TEXT,
            "10s",
            "Maximum GOP size in frames, or in seconds with an s suffix (2.5s)",
            (("-1", "infinite"),),
        ),
        OptionSpec(
            "min-keyint",
            OptionKind.TEXT,
            None,
            "Scenecuts closer than this become I-frames, not IDR. Frames, or seconds with an s suffix (2.5s)",
        ),
        OptionSpec("rc-lookahead", OptionKind.INT, 60, "Frames to look ahead for frame types"),
        OptionSpec("bframes", OptionKind.INT, 12, "Maximum consecutive B-frames (0 to 16)"),
        # Rate control
        OptionSpec("crf", OptionKind.FLOAT, 13.0, "Constant quality. Lower is better and bigger"),
        OptionSpec(
            "aq-mode",
            OptionKind.INT,
            3,
            "Adaptive quantization mode",
            (
                (0, "off"),
                (1, "variance"),
                (2, "auto-variance"),
                (3, "auto-variance, dark scene bias"),
                (4, "auto-variance, edge information"),
            ),
        ),
        OptionSpec("aq-strength", OptionKind.FLOAT, 0.70, "Adaptive quantization strength"),
        flag("cutree", False, "Lower the quality of blocks that later frames do not use"),
        OptionSpec("qcomp", OptionKind.FLOAT, 0.72, "QP curve compression"),
        OptionSpec("cbqpoffs", OptionKind.INT, -2, "Chroma Cb QP offset (-12 to 12)"),
        OptionSpec("crqpoffs", OptionKind.INT, -2, "Chroma Cr QP offset (-12 to 12)"),
        # Loop filters
        OptionSpec("deblock", OptionKind.TEXT, "-2:-2", "Deblocking filter, as tC:beta"),
        flag("sao", False, "Sample Adaptive Offset loop filter"),
        flag("sao-non-deblock", False, "Use non-deblocked pixels"),
    )

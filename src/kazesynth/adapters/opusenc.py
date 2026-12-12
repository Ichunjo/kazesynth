"""The opusenc adapter and the options the preset editor shows for it."""

from kazesynth_worker.protocol import OutputFormat

from .base import OUTPUT, Adapter, OptionKind, OptionSpec, flag


class Opusenc(Adapter):
    name = "opusenc"
    input_format = OutputFormat.WAV
    default_binary = "opusenc"
    extension = ".opus"
    lead_args = ("--ignorelength",)
    tail_args = ("-", OUTPUT)
    known_options = (
        OptionSpec("bitrate", OptionKind.FLOAT, 192.0, "Target bitrate in kbit/s (6 to 256 per channel)"),
        OptionSpec(
            "bitrate-mode",
            OptionKind.TEXT,
            "vbr",
            "How the bitrate is used",
            (("vbr", "variable"), ("cvbr", "constrained variable"), ("hard-cbr", "constant")),
            template="--{}",
        ),
        OptionSpec("comp", OptionKind.INT, 10, "Complexity (0 to 10). Higher is better and slower"),
        OptionSpec(
            "framesize",
            OptionKind.TEXT,
            None,
            "Maximum frame size in milliseconds",
            (("2.5", ""), ("5", ""), ("10", ""), ("20", "opusenc default"), ("40", ""), ("60", "")),
        ),
        OptionSpec(
            "tune",
            OptionKind.TEXT,
            None,
            "Tune low bitrates. Unset: detect",
            (("music", ""), ("speech", "")),
            template="--{}",
        ),
        flag("phase-inv", None, "Phase inversion for intensity stereo", true_flag=False),
        flag("downmix-stereo", None, "Downmix to stereo when there are more than 2 channels", false_flag=False),
        OptionSpec("max-delay", OptionKind.INT, None, "Maximum container delay in milliseconds (0 to 1000)"),
    )

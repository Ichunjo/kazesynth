from collections.abc import Mapping, Sequence
from pathlib import Path

from kazesynth_worker.protocol import NodeInfo, OutputFormat

from .base import Adapter, OptionKind, OptionSpec, OptionValue, flag, options_to_args


class Qaac(Adapter):
    name = "qaac"
    input_format = OutputFormat.WAV
    default_binary = "qaac64"
    extension = ".m4a"
    # tvbr, cvbr, abr and cbr are the rate control modes. Set only one of them.
    known_options = (
        OptionSpec("tvbr", OptionKind.INT, 127, "True VBR quality (0 to 127). Set only one mode"),
        OptionSpec("cvbr", OptionKind.INT, None, "Constrained VBR bitrate in kbit/s, 0 for the highest"),
        OptionSpec("abr", OptionKind.INT, None, "Average bitrate in kbit/s, 0 for the highest"),
        OptionSpec("cbr", OptionKind.INT, None, "Constant bitrate in kbit/s, 0 for the highest"),
        flag("he", None, "HE-AAC (not with tvbr)", false_flag=False),
        OptionSpec("quality", OptionKind.INT, 2, "Encoder quality", ((0, "fastest"), (1, ""), (2, "best"))),
        OptionSpec(
            "rate",
            OptionKind.TEXT,
            None,
            "Output sample rate: keep, auto or a number in Hz",
            (("keep", ""), ("auto", "")),
        ),
        OptionSpec("lowpass", OptionKind.INT, None, "Lowpass cut-off in Hz"),
        flag("no-delay", True, "Remove the encoder delay, for A/V sync in video", false_flag=False),
        OptionSpec(
            "gapless-mode",
            OptionKind.INT,
            None,
            "How the encoder delay is signaled",
            ((0, "iTunSMPB"), (1, "ISO standard"), (2, "both")),
        ),
        flag("threading", True, "Multi-threading", false_flag=False),
        flag("no-optimize", True, "Don't optimize MP4 container after encoding", true_flag=False),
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
            "--ignorelength",
            *options_to_args(options, self.known_options),
            *extra_args,
            "-o",
            str(output),
            "-",
        ]

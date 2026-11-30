"""The flac adapter and the options the preset editor shows for it."""

import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from kazesynth_worker.protocol import NodeInfo, OutputFormat

from .base import Adapter, OptionKind, OptionSpec, OptionValue, flag, options_to_args


class Flac(Adapter):
    name = "flac"
    input_format = OutputFormat.W64
    default_binary = "flac"
    extension = ".flac"
    # flac applies its arguments from left to right. The compression level comes first,
    # so the rows after it change the settings the level chose.
    known_options = (
        OptionSpec(
            "compression-level",
            OptionKind.INT,
            8,
            "Compression level. Higher is smaller and slower",
            ((0, "fastest"), (1, ""), (2, ""), (3, ""), (4, ""), (5, "flac default"), (6, ""), (7, ""), (8, "best")),
            template="--compression-level-{}",
        ),
        OptionSpec("blocksize", OptionKind.INT, None, "Block size in samples"),
        OptionSpec("max-lpc-order", OptionKind.INT, None, "Maximum LPC order. 0 uses only fixed predictors"),
        OptionSpec("apodization", OptionKind.TEXT, None, 'Window functions, for example "subdivide_tukey(3)"'),
        flag("exhaustive-model-search", None, "Search all models. Slow"),
        # The "off" flag is spelled --no-qlp-coeff-prec-search, and off is the default anyway.
        flag("qlp-coeff-precision-search", None, "Search all LP coefficient precisions. Slow", false_flag=False),
        flag("lax", None, "Allow files outside the FLAC subset"),
        flag("verify", True, "Decode the output again and compare"),
        OptionSpec("threads", OptionKind.INT, (os.cpu_count() or 2) // 2, "Encoding threads"),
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
            "--silent",
            "--force",
            *options_to_args(options, self.known_options),
            *extra_args,
            "--output-name",
            str(output),
            "-",
        ]

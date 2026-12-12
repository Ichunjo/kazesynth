"""Common parts of the encoder adapters."""

import re
from abc import ABC
from collections.abc import Mapping, Sequence
from enum import StrEnum
from pathlib import Path
from typing import ClassVar, NamedTuple

from kazesynth_worker.protocol import NodeInfo, OutputFormat

from ..core import Codec, EncoderProgress, OptionValue

OUTPUT = "$output"
"""In ``Adapter.tail_args``: where the output file goes."""


class OptionKind(StrEnum):
    BOOL = "bool"
    INT = "int"
    FLOAT = "float"
    TEXT = "text"


class OptionSpec(NamedTuple):
    """
    One option of a tool that the preset editor shows as a row.

    ``name`` is the key in the preset file.
    It is also the CLI name without ``--``, unless ``template`` is set.
    """

    name: str
    kind: OptionKind
    default: OptionValue
    """The value of a new preset. None leaves the option unset."""
    help: str
    choices: tuple[tuple[OptionValue, str], ...] = ()
    """(value, label) pairs the editor offers. The label may be empty. Other values stay allowed."""
    true_args: tuple[str, ...] = ()
    """Bool options only: the arguments for true."""
    false_args: tuple[str, ...] = ()
    """Bool options only: the arguments for false."""
    template: str = ""
    """
    For tools that put the value in the flag itself: one argument, with ``{}`` for the value.

    For example ``"--compression-level-{}"`` gives ``--compression-level-8``.
    """


def flag(name: str, default: bool | None, help: str, *, true_flag: bool = True, false_flag: bool = True) -> OptionSpec:
    """
    A bool option: true gives ``--name``, false gives ``--no-name``.

    Set ``true_flag`` or ``false_flag`` to False when the tool has no such flag.
    That value then sends nothing, so the tool must already use it by default.
    """
    return OptionSpec(
        name,
        OptionKind.BOOL,
        default,
        help,
        true_args=(f"--{name}",) if true_flag else (),
        false_args=(f"--no-{name}",) if false_flag else (),
    )


def options_to_args(options: Mapping[str, OptionValue], known: Sequence[OptionSpec] = ()) -> list[str]:
    """
    Turn ``{"preset": "slow", "crf": 18, "no-sao": True}`` into CLI arguments.

    Known options use their own flags and templates.
    For other options, ``True`` gives a bare flag, and ``False`` and ``None`` are skipped.
    """
    specs = {spec.name: spec for spec in known}
    args: list[str] = []
    for key, value in options.items():
        spec = specs.get(key)
        if spec is not None and spec.kind is OptionKind.BOOL and isinstance(value, bool):
            args.extend(spec.true_args if value else spec.false_args)
            continue
        if spec is not None and spec.template and value is not None and not isinstance(value, bool):
            args.append(spec.template.format(value))
            continue
        if value is None or value is False:
            continue
        option = key if key.startswith("-") else f"--{key}"
        args.append(option)
        if value is not True:
            args.append(str(value))
    return args


class Adapter(ABC):
    name: ClassVar[str]
    input_format: ClassVar[OutputFormat]
    default_binary: ClassVar[str]
    extension: ClassVar[str]
    known_options: ClassVar[tuple[OptionSpec, ...]] = ()
    """The options the preset editor shows as rows, in display order."""
    stream: ClassVar[Codec | None] = None
    """The raw stream the encoder writes, when Kazé can cut it to continue a stopped encode."""
    lead_args: ClassVar[Sequence[str]] = ()
    """Fixed arguments right after the binary."""
    tail_args: ClassVar[Sequence[str]] = ()
    """Fixed arguments at the end of the command line. ``OUTPUT`` is the output file."""

    @property
    def is_video(self) -> bool:
        return self.input_format is OutputFormat.Y4M

    def build_args(
        self,
        binary: str,
        output: Path,
        node: NodeInfo,
        *,
        options: Mapping[str, OptionValue],
        extra_args: Sequence[str],
    ) -> list[str]:
        """The full command line. The input is always stdin."""
        tail = [str(output) if arg == OUTPUT else arg for arg in self.tail_args]
        return [
            binary,
            *self.lead_args,
            *self.probe_args(node, options, extra_args),
            *options_to_args(options, self.known_options),
            *extra_args,
            *tail,
        ]

    def probe_args(
        self,
        node: NodeInfo,
        options: Mapping[str, OptionValue],
        extra_args: Sequence[str],
    ) -> Sequence[str]:
        """Arguments from the probe, before the user's options. Audio encoders have none."""
        return ()

    def parse_line(self, line: str) -> EncoderProgress | None:
        return None

    def continue_problem(self, options: Mapping[str, OptionValue], extra_args: Sequence[str]) -> str | None:
        """Why an encode with these settings cannot continue or be patched, or None if it can."""
        return None if self.stream is not None else f"{self.name} encodes cannot continue"

    def recommended_options(self) -> dict[str, OptionValue]:
        """The options of a new preset, or of "tool with recommended options" in a new job."""
        return {spec.name: spec.default for spec in self.known_options if spec.default is not None}


X26X_PRESETS: tuple[tuple[OptionValue, str], ...] = (
    ("ultrafast", ""),
    ("superfast", ""),
    ("veryfast", ""),
    ("faster", ""),
    ("fast", ""),
    ("medium", ""),
    ("slow", ""),
    ("slower", ""),
    ("veryslow", ""),
    ("placebo", ""),
)

# x264 and x265 print the same progress line format.
X26X_PROGRESS = re.compile(
    r"^\[(?P<pct>[\d.]+)%\]\s+(?P<frame>\d+)/(?P<total>\d+) frames, (?P<fps>[\d.]+) fps, "
    r"(?P<kbps>[\d.]+) kb/s(?:, eta (?P<eta>[\d:]+))?"
)
X26X_PROGRESS_NO_TOTAL = re.compile(r"^(?P<frame>\d+) frames: (?P<fps>[\d.]+) fps, (?P<kbps>[\d.]+) kb/s")


def parse_x26x_progress(line: str) -> EncoderProgress | None:
    line = line.strip()
    match = X26X_PROGRESS.match(line)
    if match:
        return EncoderProgress(
            frame=int(match["frame"]),
            total=int(match["total"]),
            fps=float(match["fps"]),
            bitrate_kbps=float(match["kbps"]),
            eta=match["eta"],
        )
    match = X26X_PROGRESS_NO_TOTAL.match(line)
    if match:
        return EncoderProgress(
            frame=int(match["frame"]),
            total=None,
            fps=float(match["fps"]),
            bitrate_kbps=float(match["kbps"]),
            eta=None,
        )
    return None

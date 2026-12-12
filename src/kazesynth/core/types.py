import os
from typing import NamedTuple

type StrOrBytesPath = str | bytes | os.PathLike[str] | os.PathLike[bytes]

type OptionValue = str | int | float | bool | None
"""A value in an encoder option of a preset or job file."""


class EncoderProgress(NamedTuple):
    """Progress parsed from one line of an encoder's output."""

    frame: int
    total: int | None
    fps: float | None
    bitrate_kbps: float | None
    eta: str | None

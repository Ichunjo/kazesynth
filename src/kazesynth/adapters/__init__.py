from .base import Adapter, EncoderProgress, OptionKind, OptionSpec, OptionValue, flag, options_to_args
from .flac import Flac
from .opusenc import Opusenc
from .qaac import Qaac
from .x264 import X264
from .x265 import X265

ADAPTERS: dict[str, Adapter] = {adapter.name: adapter for adapter in (X265(), X264(), Flac(), Opusenc(), Qaac())}

__all__ = [
    "ADAPTERS",
    "Adapter",
    "EncoderProgress",
    "OptionKind",
    "OptionSpec",
    "OptionValue",
    "flag",
    "options_to_args",
]

from collections.abc import Mapping
from typing import Final

from .base import Adapter
from .flac import Flac
from .opusenc import Opusenc
from .qaac import Qaac
from .x264 import X264
from .x265 import X265

ADAPTERS: Final[Mapping[str, Adapter]] = {
    adapter.name: adapter for adapter in (X265(), X264(), Flac(), Opusenc(), Qaac())
}

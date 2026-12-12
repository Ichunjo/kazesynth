"""Reading encoder settings from TOML tables: job file tracks and presets."""

import math
from collections.abc import Mapping
from pathlib import Path

from ..core.exception import ConfigError
from ..core.model import EncoderSettings
from ..core.types import OptionValue
from .toml_io import Table

ENCODER_KEYS = {"tool", "binary", "options", "extra_args"}


def resolve_encoder(table: Table, presets: Mapping[str, EncoderSettings], base_dir: Path) -> EncoderSettings:
    """
    Read the encoder keys of a job track or of a project preset.

    With ``preset = "<name>"``, start from that preset.
    ``options`` then replace the same preset options, and ``extra_args`` come after the preset arguments.
    ``base_dir`` is the folder of the file. A relative ``binary`` path starts there.
    """
    preset = table.string_or_none("preset")
    if preset is None:
        return table.to_encoder_settings(base_dir)

    if table.has("tool") or table.has("binary"):
        raise ConfigError(f"{table.where}: use either `preset` or `tool` and `binary`, not both")

    if preset not in presets:
        known = ", ".join(sorted(presets)) or "none"
        raise ConfigError(f"{table.where}: unknown preset {preset!r} (known presets: {known})")

    settings = presets[preset]
    return settings._replace(
        options={**settings.options, **table.options("options")},
        extra_args=(*settings.extra_args, *table.str_list("extra_args")),
    )


def parse_option_value(text: str) -> OptionValue:
    """
    Read an option value typed as text, as TOML would store it.

    ``true`` and ``false`` become booleans.
    Numbers become numbers only if the tool gets the same text (``007`` and ``1e3`` stay strings).
    """
    if text in {"true", "false"}:
        return text == "true"
    try:
        number: int | float = int(text)
    except ValueError:
        try:
            number = float(text)
        except ValueError:
            return text
        if not math.isfinite(number):
            return text
    return number if str(number) == text else text

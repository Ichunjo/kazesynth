"""Global presets: one TOML file per preset in the presets folder."""

import re
from pathlib import Path

from ..core.exception import ConfigError
from ..core.model import EncoderSettings
from .encoder import ENCODER_KEYS
from .toml_io import Table, TomlValue, dump_toml


def load_presets(directory: Path) -> dict[str, EncoderSettings]:
    presets: dict[str, EncoderSettings] = {}
    if not directory.is_dir():
        return presets
    for path in sorted(directory.glob("*.toml")):
        table = Table.load(path)
        table.check_keys(ENCODER_KEYS)
        presets[path.stem] = table.to_encoder_settings(directory)
    return presets


PRESET_NAME = re.compile(r"[A-Za-z0-9._-]+")


def preset_path(directory: Path, name: str) -> Path:
    if not PRESET_NAME.fullmatch(name):
        raise ConfigError(f"Preset names may only use letters, digits, '.', '_' and '-': {name!r}")
    return directory / f"{name}.toml"


def save_preset(directory: Path, name: str, preset: EncoderSettings) -> Path:
    data: dict[str, TomlValue] = {"tool": preset.tool}
    if preset.binary:
        data["binary"] = preset.binary
    if preset.extra_args:
        data["extra_args"] = list(preset.extra_args)
    if preset.options:
        data["options"] = dict(preset.options)
    path = preset_path(directory, name)
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_toml(data), encoding="utf-8")
    return path

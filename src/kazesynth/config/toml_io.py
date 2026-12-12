"""Reading and writing the TOML files the user can edit."""

import math
import os
import tomllib
from pathlib import Path

import tomlkit

from ..core.exception import ConfigError
from ..core.model import EncoderSettings, TrackMeta
from ..core.types import OptionValue


class Table:
    """Typed, validated access to one TOML table. Errors name the file and the key."""

    def __init__(self, data: dict[str, object], where: str) -> None:
        self._data = data
        self.where = where

    def has(self, key: str) -> bool:
        return key in self._data

    def string_or_none(self, key: str) -> str | None:
        value = self._data.get(key)
        if value is None or isinstance(value, str):
            return value
        raise self._error(key, "a string")

    def string(self, key: str) -> str:
        value = self.string_or_none(key)
        if value is None:
            raise ConfigError(f"{self.where}: `{key}` is required")
        return value

    def integer(self, key: str, default: int) -> int:
        value = self._data.get(key, default)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise self._error(key, "an integer")

    def boolean_or_none(self, key: str) -> bool | None:
        value = self._data.get(key)
        if value is None or isinstance(value, bool):
            return value
        raise self._error(key, "true or false")

    def str_list(self, key: str) -> tuple[str, ...]:
        value = self._data.get(key, [])
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return tuple(str(item) for item in value)
        raise self._error(key, "a list of strings")

    def str_dict(self, key: str) -> dict[str, str]:
        table = self.table(key)
        return {name: table.string(name) for name in table.names()}

    def options(self, key: str) -> dict[str, OptionValue]:
        table = self.table(key)
        result: dict[str, OptionValue] = {}
        for name in table.names():
            value = table.raw(name)
            if not isinstance(value, str | int | float | bool):
                raise table._error(name, "a string, number or boolean")
            result[name] = value
        return result

    def table(self, key: str) -> Table:
        value = self._data.get(key, {})
        if not isinstance(value, dict):
            raise self._error(key, "a table")
        return Table({str(k): v for k, v in value.items()}, f"{self.where} [{key}]")

    def tables(self, key: str) -> list[Table]:
        value = self._data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise self._error(key, "an array of tables")
        return [
            Table({str(k): v for k, v in item.items()}, f"{self.where} [[{key}]] #{number}")
            for number, item in enumerate(value, 1)
            if isinstance(item, dict)
        ]

    def names(self) -> list[str]:
        return list(self._data)

    def raw(self, key: str) -> object:
        return self._data.get(key)

    def check_keys(self, allowed: set[str]) -> None:
        unknown = sorted(set(self._data) - allowed)
        if unknown:
            raise ConfigError(f"{self.where}: unknown key(s) {', '.join(unknown)}")

    def to_encoder_settings(self, base_dir: Path) -> EncoderSettings:
        binary = self.string_or_none("binary")
        return EncoderSettings(
            tool=self.string("tool"),
            binary=_binary_path(base_dir, binary) if binary is not None else None,
            options=self.options("options"),
            extra_args=self.str_list("extra_args"),
        )

    def to_track_meta(self) -> TrackMeta:
        return TrackMeta(
            language=self.string_or_none("language"),
            name=self.string_or_none("name"),
            default=self.boolean_or_none("default"),
            forced=self.boolean_or_none("forced"),
        )

    @classmethod
    def load(cls, path: Path) -> Table:
        try:
            with path.open("rb") as file:
                return cls(tomllib.load(file), str(path))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise ConfigError(f"{path}: {error}") from error

    def _error(self, key: str, expected: str) -> ConfigError:
        return ConfigError(f"{self.where}: `{key}` must be {expected}, got {self._data.get(key)!r}")


def _binary_path(base_dir: Path, binary: str) -> str:
    """
    Make a relative ``binary`` path start at ``base_dir``, not at the current folder of the process that runs jobs.

    A bare name, like ``x265``, stays as it is, so it is found in PATH.
    ``shutil.which`` uses the same rule: only a value with a folder part is a path.
    """
    if not os.path.dirname(binary) or Path(binary).is_absolute():  # ruff: ignore[os-path-dirname] - pathlib turns "./x265" into "x265"
        return binary
    return str((base_dir / binary).resolve())


type TomlValue = str | int | float | bool | list[str] | dict[str, OptionValue]


def check_writable(value: object) -> None:
    """Raise :class:`ConfigError` for values TOML cannot store faithfully (``nan``, ``inf``)."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ConfigError(f"cannot write {value} to TOML")
    if isinstance(value, list):
        for item in value:
            check_writable(item)
    elif isinstance(value, dict):
        for item in value.values():
            check_writable(item)


def dump_toml(data: dict[str, TomlValue]) -> str:
    """Write a flat document. Dict values become ``[sections]`` after the plain keys."""
    check_writable(data)
    document = tomlkit.document()
    try:
        for key, value in data.items():
            document[key] = value
    except (TypeError, ValueError) as error:
        raise ConfigError(f"cannot write {data!r} to TOML: {error}") from error
    return tomlkit.dumps(document)


def may_have_comments(path: Path) -> bool:
    return path.is_file() and b"#" in path.read_bytes()

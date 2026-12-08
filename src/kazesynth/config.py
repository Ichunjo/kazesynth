"""
Settings and presets, stored as TOML files the user can edit.

``settings.toml``::

    theme = "catppuccin-frappe"                     # TUI theme, a Textual built-in name
    default_python = "C:/VapourSynth/python.exe"   # used when no venv is found
    on_failure = "stop"                             # default for new queues: stop | continue
    max_parallel_jobs = 0                           # limit over all queues, 0 = no limit

    [tools]                                         # binaries, when they are not in PATH
    x265 = "D:/tools/x265.exe"

A preset (``presets/<name>.toml``) has the encoder keys of a job file track.

A ``binary`` with a folder part is a path, and a relative path starts at the folder of its file.
A bare name, like ``x265``, is found in PATH.

A project can have its own presets, in ``kaze.toml`` or in ``[tool.kaze]`` of ``pyproject.toml``::

    [presets.x265-show]                             # [tool.kaze.presets.x265-show] in pyproject.toml
    tool = "x265"
    options = { crf = 15 }

    [presets.x265-slow]                             # builds on the global preset x265-slow
    preset = "x265-slow"
    options = { crf = 20 }                          # replaces only crf

It can also have job templates: job files with ``{name}`` placeholders (see ``jobtemplate.py``)::

    [jobs.show]                                     # [tool.kaze.jobs.show] in pyproject.toml
    script = "{ep}.py"
"""

import math
import os
import re
import shutil
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

import tomlkit

from .adapters import OptionValue
from .exception import ConfigError
from .model import EncoderSettings, OnFailure, TrackMeta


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
        """``base_dir`` is the folder of the file. A relative ``binary`` path starts there."""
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


SETTINGS_KEYS = {"theme", "default_python", "on_failure", "max_parallel_jobs", "keep_awake", "tools"}


class Settings(NamedTuple):
    default_python: Path | None = None
    on_failure: OnFailure = OnFailure.STOP
    max_parallel_jobs: int = 0
    tools: Mapping[str, str] = {}
    theme: str | None = None
    """TUI theme name (a Textual built-in, e.g. "catppuccin-frappe"). None: the app default."""
    keep_awake: bool = True
    """Stop the computer from sleeping when idle while jobs run."""

    def resolve_binary(self, tool: str, default: str, explicit: str | None = None) -> str | None:
        """
        Find a tool: the job or preset ``binary``, then ``[tools]``, then PATH.

        Returns None if the file is missing or not executable.
        """
        candidate = explicit or self.tools.get(tool) or default
        return shutil.which(candidate)

    def save(self, path: Path) -> None:
        data: dict[str, TomlValue] = {
            "on_failure": str(self.on_failure),
            "max_parallel_jobs": self.max_parallel_jobs,
            "keep_awake": self.keep_awake,
        }

        if self.theme is not None:
            data = {"theme": self.theme, **data}
        if self.default_python is not None:
            data = {"default_python": str(self.default_python), **data}
        if self.tools:
            data["tools"] = dict(self.tools)

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_toml(data), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Settings:
        if not path.is_file():
            return cls()

        table = Table.load(path)
        table.check_keys(SETTINGS_KEYS)
        default_python = table.string_or_none("default_python")

        try:
            on_failure = OnFailure(table.string_or_none("on_failure") or OnFailure.STOP)
        except ValueError:
            raise ConfigError(f"{path}: `on_failure` must be one of {', '.join(OnFailure)}") from None

        return cls(
            default_python=Path(default_python) if default_python else None,
            on_failure=on_failure,
            max_parallel_jobs=table.integer("max_parallel_jobs", 0),
            tools=table.str_dict("tools"),
            theme=table.string_or_none("theme"),
            keep_awake=table.boolean_or_none("keep_awake") is not False,
        )


def load_presets(directory: Path) -> dict[str, EncoderSettings]:
    """Load every ``*.toml`` file in ``directory``. The file name is the preset name."""
    presets: dict[str, EncoderSettings] = {}
    if not directory.is_dir():
        return presets
    for path in sorted(directory.glob("*.toml")):
        table = Table.load(path)
        table.check_keys(ENCODER_KEYS)
        presets[path.stem] = table.to_encoder_settings(directory)
    return presets


PROJECT_FILE = "kaze.toml"
PYPROJECT_FILE = "pyproject.toml"
PRESET_KEYS = {"preset", *ENCODER_KEYS}
"""The keys of a project preset. ``PROJECT_TEMPLATE`` must list them all."""
PROJECT_TEMPLATE = """\
# Kazé project file. Lines that start with "#" are comments.
# Kazé uses it for the job files and commands in this folder and in its subfolders.
# Relative paths start at the folder of this file.
# Edit this file to change a preset or a job template. The TUI cannot change them.
# In a pyproject.toml, write the same tables under [tool.kaze], like [tool.kaze.presets.x265-show].

# Project presets. They win over global presets with the same name.
# A preset has the encoder keys of a job file track.
[presets.x265-show]
tool = "x265"                          # x264, x265, flac, opusenc or qaac.
options = { preset = "slower", crf = 15 }
# binary = "tools/x265.exe"            # Default: [tools] in the settings, then PATH.
# extra_args = []                      # Encoder arguments, passed unchanged.

# A preset can build on a global preset, from <config>/presets.
# options then replace the same options, and extra_args come after the global arguments.
# The base must be a global preset, not another project preset.
# [presets.x265-slow]
# preset = "x265-slow"
# options = { crf = 20 }

# A job template: a job file with {placeholders} in its strings, and an optional queue.
# "kaze batch show ep=01..12" makes 12 jobs.
# Without values, Kazé finds them from the files that match script.
[jobs.show]
# name = "Show - {ep}"                 # Default: the template name and the values, like show_01.
script = "ep{ep}.vpy"                  # Matches ep01.vpy and ep02.vpy.
# python = ".venv/Scripts/python.exe"  # Default: a venv next to the script.
# queue = "show"                       # Default: the default queue. "kaze add --queue" wins.
# args = { episode = "{ep}" }          # For one script that gets the episode as an argument.

# One [[jobs.show.track]] for each script output to encode.
# "first" and "last" are the lowest and highest output of the kind the tool needs (video or audio).
[[jobs.show.track]]
node = "last"                          # The output index, as in set_output(), or "first" or "last".
preset = "x265-show"                   # A preset, or tool and binary as in the next track.
# options = { crf = 14 }               # Replace the same preset options.
# extra_args = []                      # Come after the preset arguments.
# output = "ep{ep}.hevc"               # Default: <template name>_<values>_<node>.<ext>,
#                                      # in a raw folder next to the MKV when the job muxes.
# language = "jpn"                     # Mux properties of the track.
# name = "Japanese"
# default = true
# forced = false

# [[jobs.show.track]]
# node = "last"
# tool = "flac"                        # x264, x265, flac, opusenc or qaac.
# binary = "tools/flac.exe"            # Default: [tools] in the settings, then PATH.

# Mux the tracks into one MKV file with mkvmerge.
# [jobs.show.mux]
# output = "out/Show - {ep}.mkv"       # Kazé makes the out folder.
# title = "Show - Episode {ep}"
# keep_intermediates = false           # Delete the encoded track files after the mux.
# chapters = "chapters/ep{ep}.xml"     # A chapter file (XML or OGM text).
# attachments = ["fonts/*"]            # Files to attach. * and ? work in the file name.
# extra_args = []                      # mkvmerge arguments, passed unchanged.

# Files muxed as they are, for example subtitles.
# [[jobs.show.mux.input]]
# path = "subs/ep{ep}.ass"
# track = 0                            # The track ID in this file that gets the properties below.
# language = "eng"                     # Mux properties of the track.
# name = "English"
# default = true
# forced = false
# args = []                            # mkvmerge options for this file.
"""
"""``kaze template kaze.toml`` writes it. Only the commented lines need a global preset."""


class ProjectConfig(NamedTuple):
    """
    The Kazé settings of one project.

    Only the TUI and the CLI read them, never the process that runs jobs.
    That process serves every project.
    Their values are copied into each job instead, as presets always are.
    """

    path: Path
    presets: Mapping[str, EncoderSettings]
    """
    Win over the global presets with the same name.
    A preset that builds on a global preset is already merged with it.
    """
    bases: Mapping[str, str] = {}
    """The global preset that a project preset builds on, by project preset name."""
    jobs: Mapping[str, Table] = {}
    """
    Job templates, by name, as they are in the file.
    ``jobtemplate.expand`` reads them when jobs are added.
    """

    @classmethod
    def find(cls, folder: Path, global_presets: Mapping[str, EncoderSettings]) -> ProjectConfig | None:
        """
        Return the config of ``folder``, or of its closest parent that has one.

        In one folder, ``kaze.toml`` wins over ``pyproject.toml``.
        A ``pyproject.toml`` without ``[tool.kaze]`` does not count.
        A project preset can build on one of ``global_presets``.
        """
        folder = folder.resolve()
        for candidate in (folder, *folder.parents):
            for name in (PROJECT_FILE, PYPROJECT_FILE):
                config = cls._load(candidate / name, global_presets)
                if config is not None:
                    return config
        return None

    @classmethod
    def _load(cls, path: Path, global_presets: Mapping[str, EncoderSettings]) -> ProjectConfig | None:
        if not path.is_file():
            return None

        table = Table.load(path)
        if path.name == PYPROJECT_FILE:
            tool = table.table("tool")
            if not tool.has("kaze"):
                return None
            table = tool.table("kaze")

        table.check_keys({"presets", "jobs"})
        presets_table = table.table("presets")
        presets: dict[str, EncoderSettings] = {}
        bases: dict[str, str] = {}
        for name in presets_table.names():
            preset = presets_table.table(name)
            preset.check_keys(PRESET_KEYS)
            base = preset.string_or_none("preset")
            if base is not None:
                # Only global presets: no chains, and no loops.
                if base not in global_presets and base in presets_table.names():
                    raise ConfigError(
                        f"{preset.where}: {base!r} is a project preset. "
                        "A project preset can only build on a global preset"
                    )
                bases[name] = base
            presets[name] = resolve_encoder(preset, global_presets, path.parent)

        jobs_table = table.table("jobs")
        jobs = {name: jobs_table.table(name) for name in jobs_table.names()}
        return cls(path=path, presets=presets, bases=bases, jobs=jobs)


# Writing
PRESET_NAME = re.compile(r"[A-Za-z0-9._-]+")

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
    """True if saving over ``path`` could lose comments the user wrote."""
    return path.is_file() and b"#" in path.read_bytes()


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

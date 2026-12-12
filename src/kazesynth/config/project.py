"""The project file: kaze.toml, or [tool.kaze] in pyproject.toml."""

from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from ..core.exception import ConfigError
from ..core.model import EncoderSettings
from .encoder import ENCODER_KEYS, resolve_encoder
from .toml_io import Table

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

# A preset can build on another preset of this file, or on a global preset from <config>/presets.
# options then replace the same options, and extra_args come after the arguments of the base.
# [presets.x265-slow]
# preset = "x265-slow"                 # The global x265-slow.
# options = { crf = 20 }

# [presets.x265-grain]
# preset = "x265-show"                 # The project preset above.
# options = { aq-mode = 3 }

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
    A preset that builds on another preset is already merged with it.
    """
    bases: Mapping[str, str] = {}
    """
    The preset that a project preset builds on, by project preset name.
    It is a project preset, unless it has the name of the project preset itself.
    """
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
        A project preset can build on another project preset or on one of ``global_presets``.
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
        names = presets_table.names()
        resolved: dict[str, EncoderSettings] = {}
        bases: dict[str, str] = {}
        chain: list[str] = []

        def resolve(name: str) -> EncoderSettings:
            if name in resolved:
                return resolved[name]
            if name in chain:
                loop = " -> ".join([*chain[chain.index(name) :], name])
                raise ConfigError(f"{presets_table.where}: presets build on each other in a loop: {loop}")

            preset = presets_table.table(name)
            preset.check_keys(PRESET_KEYS)
            base = preset.string_or_none("preset")
            available = global_presets
            if base is not None:
                bases[name] = base
                if base != name and base in names:
                    chain.append(name)
                    available = {base: resolve(base)}
                    chain.pop()
            resolved[name] = resolve_encoder(preset, available, path.parent)
            return resolved[name]

        presets = {name: resolve(name) for name in names}

        jobs_table = table.table("jobs")
        jobs = {name: jobs_table.table(name) for name in jobs_table.names()}
        return cls(path=path, presets=presets, bases=bases, jobs=jobs)

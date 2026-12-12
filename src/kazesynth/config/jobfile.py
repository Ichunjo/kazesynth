"""
Job files (TOML) and their JSON form in the store.
Presets are copied into the job when it is loaded, so editing a preset later does not change queued jobs.
"""

import json
from collections.abc import Mapping
from pathlib import Path

import tomlkit

from ..adapters import Adapter
from ..core.exception import ConfigError
from ..core.model import RAW_FOLDER, EncoderSettings, ExtraInput, JobSpec, MuxSpec, NodeRef, TrackSpec
from .encoder import ENCODER_KEYS, resolve_encoder
from .project import ProjectConfig
from .toml_io import Table, check_writable

_META_KEYS = {"language", "name", "default", "forced"}
# The keys of each table of a job file. TEMPLATE and project.PROJECT_TEMPLATE list them all.
JOB_KEYS = {"name", "script", "python", "args", "track", "mux"}
TRACK_KEYS = {"node", "preset", "output", *ENCODER_KEYS, *_META_KEYS}
MUX_KEYS = {"output", "title", "keep_intermediates", "chapters", "attachments", "extra_args", "input"}
MUX_INPUT_KEYS = {"path", "track", "args", *_META_KEYS}
TEMPLATE = """\
# Kazé job file. Lines that start with "#" are comments.
# Relative paths start at the folder of this file.

# name = "Episode 01"                  # Default: the file name.
script = "script.vpy"                  # The VapourSynth script.
# python = ".venv/Scripts/python.exe"  # Default: a venv next to the script.

# Script arguments, like vspipe --arg.
# [args]
# episode = "01"

# One [[track]] for each script output to encode.
# "first" and "last" are the lowest and highest output of the kind the tool needs (video or audio).
[[track]]
node = 0                               # The output index, as in set_output(), or "first" or "last".
tool = "x265"                          # x264, x265, flac, opusenc or qaac.
# binary = "tools/x265.exe"            # Default: [tools] in the settings, then PATH.
# options = { crf = 16 }               # Encoder options.
# extra_args = []                      # Encoder arguments, passed unchanged.
# output = "episode.hevc"              # Default: <job file name>_<node>.<ext>,
#                                      # in a raw folder next to the MKV when the job muxes.
# language = "jpn"                     # Mux properties of the track.
# name = "Japanese"
# default = true
# forced = false
# A binary without a folder, like "x265-mod", is found in PATH.

# A track can use a saved preset instead of tool and binary.
# options then replace the same preset options, and extra_args come after the preset arguments.
# Presets come from the presets folder, and from a kaze.toml or a pyproject.toml [tool.kaze] in this folder or a parent.
# [[track]]
# node = 1
# preset = "flac"                      # <config>/presets/flac.toml, or a project preset.

# Mux the tracks into one MKV file with mkvmerge.
# [mux]
# output = "episode.mkv"
# title = "Episode 01"
# keep_intermediates = true            # Keep the encoded track files after the mux.
# chapters = "chapters.xml"            # A chapter file (XML or OGM text).
# attachments = ["fonts/*"]            # Files to attach. * and ? work in the file name.
# extra_args = []                      # mkvmerge arguments, passed unchanged.

# Files muxed as they are, for example subtitles.
# [[mux.input]]
# path = "episode.ass"
# track = 0                            # The track ID in this file that gets the properties below.
# language = "eng"                     # Mux properties of the track.
# name = "English"
# default = true
# forced = false
# args = []                            # mkvmerge options for this file.
"""


def parse_job(
    table: Table,
    *,
    base_dir: Path,
    default_name: str,
    presets: Mapping[str, EncoderSettings],
    adapters: Mapping[str, Adapter],
) -> JobSpec:
    table.check_keys(JOB_KEYS)
    name = table.string_or_none("name") or default_name
    python = table.string_or_none("python")

    mux: MuxSpec | None = None
    if table.has("mux"):
        mux_table = table.table("mux")
        mux_table.check_keys(MUX_KEYS)

        inputs: list[ExtraInput] = []
        for item in mux_table.tables("input"):
            item.check_keys(MUX_INPUT_KEYS)
            inputs.append(
                ExtraInput(
                    path=_path(base_dir, item.string("path")),
                    track=item.integer("track", 0),
                    meta=item.to_track_meta(),
                    args=item.str_list("args"),
                )
            )
        keep = mux_table.boolean_or_none("keep_intermediates")
        chapters = mux_table.string_or_none("chapters")
        mux = MuxSpec(
            output=_path(base_dir, mux_table.string("output")),
            title=mux_table.string_or_none("title"),
            extra_inputs=tuple(inputs),
            extra_args=mux_table.str_list("extra_args"),
            keep_intermediates=True if keep is None else keep,
            chapters=_path(base_dir, chapters) if chapters else None,
            attachments=tuple(_path(base_dir, entry) for entry in mux_table.str_list("attachments")),
        )

    tracks: list[TrackSpec] = []
    for track in table.tables("track"):
        track.check_keys(TRACK_KEYS)
        node = _node(track)
        encoder = resolve_encoder(track, presets, base_dir)
        adapter = adapters.get(encoder.tool)
        if adapter is None:
            raise ConfigError(f"{track.where}: unknown tool {encoder.tool!r} (known: {', '.join(sorted(adapters))})")

        file_name = f"{default_name}_{node}{adapter.extension}"
        if explicit := track.string_or_none("output"):
            output = _path(base_dir, explicit)
        elif mux is not None:
            output = mux.output.parent / RAW_FOLDER / file_name
        else:
            output = _path(base_dir, file_name)
        tracks.append(TrackSpec(node=node, encoder=encoder, output=output, meta=track.to_track_meta()))

    if not tracks:
        raise ConfigError(f"{table.where}: a job needs at least one [[track]]")

    return JobSpec(
        name=name,
        script=_path(base_dir, table.string("script")),
        tracks=tuple(tracks),
        python=_path(base_dir, python) if python else None,
        script_args=table.str_dict("args"),
        mux=mux,
    )


def _path(base: Path, value: str) -> Path:
    return path if (path := Path(value)).is_absolute() else (base / path).resolve()


def _node(track: Table) -> NodeRef:
    match track.raw("node"):
        case "first":
            return "first"
        case "last":
            return "last"
        case int(index) if index >= 0 and not isinstance(index, bool):
            return index
        case _:
            raise ConfigError(f'{track.where}: `node` is required and must be 0 or more, "first" or "last"')


def load_job_file(path: Path, presets: Mapping[str, EncoderSettings], adapters: Mapping[str, Adapter]) -> JobSpec:
    """
    Read a job file.

    ``presets`` are the global presets.
    The presets of the job file's own project win over them, whatever the current folder is.
    """
    table = Table.load(path)
    base_dir = path.parent.resolve()
    project = ProjectConfig.find(base_dir, presets)

    if project is not None:
        presets = {**presets, **project.presets}

    return parse_job(table, base_dir=base_dir, default_name=path.stem, presets=presets, adapters=adapters)


def job_file_text(spec: JobSpec, folder: Path) -> str:
    """
    Write a spec as a job file.

    Paths inside ``folder`` are relative, so the folder can move as a whole.
    Encoder settings are written inline, since a job does not keep preset names.
    """
    base = folder.resolve()

    def path_text(path: Path) -> str:
        return path.relative_to(base).as_posix() if path.is_relative_to(base) else str(path)

    try:
        doc = tomlkit.document()
        doc.add(tomlkit.comment("Kazé job file"))
        doc["name"] = spec.name
        doc["script"] = path_text(spec.script)

        if spec.python is not None:
            doc["python"] = path_text(spec.python)

        if spec.script_args:
            args = tomlkit.table()
            for key, value in spec.script_args.items():
                args[key] = value
            doc["args"] = args

        tracks = tomlkit.aot()
        for track in spec.tracks:
            table = tomlkit.table()
            table["node"] = track.node
            table["tool"] = track.encoder.tool

            if track.encoder.binary is not None:
                table["binary"] = track.encoder.binary

            if track.encoder.options:
                check_writable(track.encoder.options)
                options = tomlkit.inline_table()
                for key, value in track.encoder.options.items():
                    options[key] = value
                table["options"] = options

            if track.encoder.extra_args:
                table["extra_args"] = list(track.encoder.extra_args)
            table["output"] = path_text(track.output)

            for key, value in track.meta.to_dict().items():
                table[key] = value
            tracks.append(table)

        doc["track"] = tracks
        if spec.mux is not None:
            mux = tomlkit.table()
            mux["output"] = path_text(spec.mux.output)
            if spec.mux.title is not None:
                mux["title"] = spec.mux.title
            mux["keep_intermediates"] = spec.mux.keep_intermediates
            if spec.mux.chapters is not None:
                mux["chapters"] = path_text(spec.mux.chapters)
            if spec.mux.attachments:
                mux["attachments"] = [path_text(entry) for entry in spec.mux.attachments]
            if spec.mux.extra_args:
                mux["extra_args"] = list(spec.mux.extra_args)

            inputs = tomlkit.aot()
            for extra in spec.mux.extra_inputs:
                item = tomlkit.table()
                item["path"] = path_text(extra.path)
                item["track"] = extra.track
                if extra.args:
                    item["args"] = list(extra.args)
                for key, value in extra.meta.to_dict().items():
                    item[key] = value
                inputs.append(item)

            if inputs:
                mux["input"] = inputs
            doc["mux"] = mux
        return tomlkit.dumps(doc)
    except (TypeError, ValueError) as error:
        raise ConfigError(f"cannot write the job to TOML: {error}") from error


def write_job_file(spec: JobSpec, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(job_file_text(spec, path.parent), encoding="utf-8")


def spec_to_json(spec: JobSpec) -> str:
    """Serialize a spec in the job file format, with absolute paths and presets inline."""
    data: dict[str, object] = {
        "name": spec.name,
        "script": str(spec.script),
        "args": dict(spec.script_args),
        "track": [
            {"node": t.node, "output": str(t.output), **t.encoder.to_dict(), **t.meta.to_dict()} for t in spec.tracks
        ],
    }
    if spec.python is not None:
        data["python"] = str(spec.python)
    if spec.mux is not None:
        mux: dict[str, object] = {
            "output": str(spec.mux.output),
            "keep_intermediates": spec.mux.keep_intermediates,
            "extra_args": list(spec.mux.extra_args),
            "input": [
                {"path": str(i.path), "track": i.track, "args": list(i.args), **i.meta.to_dict()}
                for i in spec.mux.extra_inputs
            ],
        }
        if spec.mux.title is not None:
            mux["title"] = spec.mux.title
        if spec.mux.chapters is not None:
            mux["chapters"] = str(spec.mux.chapters)
        if spec.mux.attachments:
            mux["attachments"] = [str(entry) for entry in spec.mux.attachments]
        data["mux"] = mux
    return json.dumps(data)


def spec_from_json(text: str, adapters: Mapping[str, Adapter]) -> JobSpec:
    raw: object = json.loads(text)
    if not isinstance(raw, dict):
        raise ConfigError("stored job is not an object")
    table = Table({str(key): value for key, value in raw.items()}, "stored job")
    # All paths are absolute and presets are inline, so base_dir and presets are unused.
    return parse_job(table, base_dir=Path.cwd(), default_name="job", presets={}, adapters=adapters)

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from kazesynth.adapters import ADAPTERS
from kazesynth.config.jobfile import job_file_text, load_job_file, spec_from_json, spec_to_json, write_job_file
from kazesynth.core.exception import ConfigError
from kazesynth.core.model import EncoderSettings, ExtraInput, TrackMeta

PRESETS = {"x265-slow": EncoderSettings(tool="x265", options={"preset": "slow", "crf": 15})}

JOB = """
name = "Episode 01"
script = "scripts/ep01.vpy"

[args]
episode = "01"

[[track]]
node = 0
preset = "x265-slow"
language = "jpn"
default = true

[[track]]
node = 1
tool = "flac"
options = { compression-level-8 = true }
output = "out/audio.flac"

[mux]
output = "ep01.mkv"
title = "Episode 01"
keep_intermediates = false
chapters = "chapters.xml"
attachments = ["fonts/*.ttf", "cover.jpg"]

[[mux.input]]
path = "ep01.ass"
language = "eng"
name = "Subtitles"
args = ["--sub-charset", "0:UTF-8"]
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "ep01.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_load_job_file(tmp_path: Path) -> None:
    spec = load_job_file(_write(tmp_path, JOB), PRESETS, ADAPTERS)

    assert spec.name == "Episode 01"
    assert spec.script == (tmp_path / "scripts" / "ep01.vpy").resolve()
    assert spec.script_args == {"episode": "01"}
    assert spec.python is None

    video, audio = spec.tracks
    assert video.encoder == PRESETS["x265-slow"], "the preset is copied into the job"
    assert video.output == (tmp_path / "raw" / "ep01_0.hevc").resolve(), "default output, next to the MKV"
    assert video.meta == TrackMeta(language="jpn", default=True)
    assert audio.encoder == EncoderSettings(tool="flac", options={"compression-level-8": True})
    assert audio.output == (tmp_path / "out" / "audio.flac").resolve()

    assert spec.mux is not None
    assert spec.mux.output == (tmp_path / "ep01.mkv").resolve()
    assert spec.mux.keep_intermediates is False
    assert spec.mux.chapters == (tmp_path / "chapters.xml").resolve()
    assert spec.mux.attachments == ((tmp_path / "fonts" / "*.ttf").resolve(), (tmp_path / "cover.jpg").resolve()), (
        "patterns are kept, not expanded"
    )
    assert spec.mux.extra_inputs == (
        ExtraInput(
            path=(tmp_path / "ep01.ass").resolve(),
            meta=TrackMeta(language="eng", name="Subtitles"),
            args=("--sub-charset", "0:UTF-8"),
        ),
    )


def test_json_round_trip(tmp_path: Path) -> None:
    spec = load_job_file(_write(tmp_path, JOB), PRESETS, ADAPTERS)
    assert spec_from_json(spec_to_json(spec), ADAPTERS) == spec


def test_json_leaves_out_unset_chapters_and_attachments(tmp_path: Path) -> None:
    # An older background process rejects keys it does not know.
    spec = load_job_file(_write(tmp_path, JOB), PRESETS, ADAPTERS)
    assert spec.mux is not None
    plain = spec._replace(mux=spec.mux._replace(chapters=None, attachments=()))
    mux = json.loads(spec_to_json(plain))["mux"]
    assert "chapters" not in mux
    assert "attachments" not in mux


def test_track_overrides_preset(tmp_path: Path) -> None:
    presets = {
        "x265-slow": EncoderSettings(
            tool="x265", binary="x265-mod", options={"preset": "slow", "crf": 15}, extra_args=("--no-sao",)
        )
    }
    text = (
        'script = "a.vpy"\n[[track]]\nnode = 0\npreset = "x265-slow"\n'
        'options = { crf = 16, aq-mode = 3 }\nextra_args = ["--sao"]\n'
    )

    spec = load_job_file(_write(tmp_path, text), presets, ADAPTERS)

    assert spec.tracks[0].encoder == EncoderSettings(
        tool="x265",
        binary="x265-mod",
        options={"preset": "slow", "crf": 16, "aq-mode": 3},
        extra_args=("--no-sao", "--sao"),
    ), "track options replace preset options and track arguments come last"
    assert presets["x265-slow"].options == {"preset": "slow", "crf": 15}, "the preset itself does not change"


def test_job_file_uses_the_presets_of_its_project(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text(
        '[presets.x265-slow]\ntool = "x265"\noptions = { crf = 20 }\n[presets.show-audio]\ntool = "flac"\n',
        encoding="utf-8",
    )
    folder = tmp_path / "jobs"
    folder.mkdir()
    text = (
        'script = "a.vpy"\n'
        '[[track]]\nnode = 0\npreset = "x265-slow"\n'
        '[[track]]\nnode = 1\npreset = "show-audio"\n'
        '[[track]]\nnode = 2\npreset = "global-only"\n'
    )
    presets = {**PRESETS, "global-only": EncoderSettings(tool="opusenc")}

    spec = load_job_file(_write(folder, text), presets, ADAPTERS)

    assert [track.encoder for track in spec.tracks] == [
        EncoderSettings(tool="x265", options={"crf": 20}),
        EncoderSettings(tool="flac"),
        EncoderSettings(tool="opusenc"),
    ], "a project preset wins over a global preset with the same name"


def test_track_overrides_a_project_preset_built_on_a_global_preset(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text(
        '[presets.x265-slow]\npreset = "x265-slow"\noptions = { crf = 20 }\nextra_args = ["--no-sao"]\n',
        encoding="utf-8",
    )
    text = 'script = "a.vpy"\n[[track]]\nnode = 0\npreset = "x265-slow"\noptions = { aq-mode = 3 }\n'

    spec = load_job_file(_write(tmp_path, text), PRESETS, ADAPTERS)

    assert spec.tracks[0].encoder == EncoderSettings(
        tool="x265", options={"preset": "slow", "crf": 20, "aq-mode": 3}, extra_args=("--no-sao",)
    ), "the global preset, then the project preset, then the track"


def test_relative_binary_starts_at_the_folder_of_its_file(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text('[presets.audio]\ntool = "flac"\nbinary = "tools/flac.exe"\n', encoding="utf-8")
    folder = tmp_path / "season 1"
    folder.mkdir()
    text = (
        'script = "a.vpy"\n'
        '[[track]]\nnode = 0\ntool = "x265"\nbinary = "tools/x265.exe"\n'
        '[[track]]\nnode = 1\npreset = "audio"\n'
        '[[track]]\nnode = 2\ntool = "opusenc"\nbinary = "opusenc-mod"\n'
    )

    spec = load_job_file(_write(folder, text), {}, ADAPTERS)

    assert [track.encoder.binary for track in spec.tracks] == [
        str((folder / "tools" / "x265.exe").resolve()),
        str((tmp_path / "tools" / "flac.exe").resolve()),
        "opusenc-mod",
    ], "the job file's folder, the project file's folder, and a name found in PATH"
    assert spec_from_json(spec_to_json(spec), ADAPTERS) == spec, "the stored job does not depend on the current folder"


def test_default_name_is_file_name(tmp_path: Path) -> None:
    spec = load_job_file(_write(tmp_path, 'script = "a.vpy"\n[[track]]\nnode = 0\ntool = "x264"\n'), {}, ADAPTERS)
    assert spec.name == "ep01"
    assert spec.mux is None
    assert spec.tracks[0].output == (tmp_path / "ep01_0.264").resolve(), "without a mux, the track is the result"


def test_muxed_tracks_go_to_a_raw_folder_next_to_the_mkv(tmp_path: Path) -> None:
    text = (
        'script = "a.vpy"\n'
        '[[track]]\nnode = 0\ntool = "x265"\n'
        '[[track]]\nnode = 1\ntool = "flac"\noutput = "audio.flac"\n'
        '[mux]\noutput = "out/ep01.mkv"\n'
    )
    spec = load_job_file(_write(tmp_path, text), {}, ADAPTERS)

    assert [track.output for track in spec.tracks] == [
        (tmp_path / "out" / "raw" / "ep01_0.hevc").resolve(),
        (tmp_path / "audio.flac").resolve(),
    ], "an explicit output wins"


def test_node_can_be_first_or_last(tmp_path: Path) -> None:
    text = 'script = "a.vpy"\n[[track]]\nnode = "last"\ntool = "x265"\n[[track]]\nnode = "first"\ntool = "flac"\n'
    spec = load_job_file(_write(tmp_path, text), {}, ADAPTERS)

    assert [track.node for track in spec.tracks] == ["last", "first"]
    assert [track.output.name for track in spec.tracks] == ["ep01_last.hevc", "ep01_first.flac"]
    assert spec_from_json(spec_to_json(spec), ADAPTERS) == spec
    copy = tmp_path / "copy.toml"
    write_job_file(spec, copy)
    assert load_job_file(copy, {}, ADAPTERS) == spec


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('script = "a.vpy"\n', "at least one"),
        ('[[track]]\nnode = 0\ntool = "x265"\n', "`script` is required"),
        ('script = "a.vpy"\n[[track]]\ntool = "x265"\n', "`node` is required"),
        ('script = "a.vpy"\n[[track]]\nnode = -1\ntool = "x265"\n', "`node` is required"),
        ('script = "a.vpy"\n[[track]]\nnode = "middle"\ntool = "x265"\n', "`node` is required"),
        ('script = "a.vpy"\n[[track]]\nnode = true\ntool = "x265"\n', "`node` is required"),
        ('script = "a.vpy"\n[[track]]\nnode = 0\npreset = "nope"\n', "unknown preset 'nope'"),
        ('script = "a.vpy"\n[[track]]\nnode = 0\ntool = "ffmpeg"\n', "unknown tool 'ffmpeg'"),
        ('script = "a.vpy"\n[[track]]\nnode = 0\npreset = "x265-slow"\ntool = "x265"\n', "either `preset`"),
        ('script = "a.vpy"\n[[track]]\nnode = 0\npreset = "x265-slow"\nbinary = "x265"\n', "either `preset`"),
        ('script = "a.vpy"\n[[track]]\nnode = 0\ntool = "x265"\ncrf = 18\n', "unknown key"),
        ('script = "a.vpy"\n[[track]]\nnode = 0\ntool = "x265"\n[mux]\ntitle = "x"\n', "`output` is required"),
    ],
)
def test_bad_job_files(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_job_file(_write(tmp_path, text), PRESETS, ADAPTERS)


def test_write_job_file_round_trip(tmp_path: Path) -> None:
    spec = load_job_file(_write(tmp_path, JOB), PRESETS, ADAPTERS)
    copy = tmp_path / "copy.toml"
    write_job_file(spec, copy)
    assert load_job_file(copy, {}, ADAPTERS) == spec


def test_written_paths_are_relative_inside_the_folder(tmp_path: Path) -> None:
    spec = load_job_file(_write(tmp_path, JOB), PRESETS, ADAPTERS)
    text = job_file_text(spec, tmp_path)
    assert 'script = "scripts/ep01.vpy"' in text
    assert 'output = "out/audio.flac"' in text
    assert 'attachments = ["fonts/*.ttf", "cover.jpg"]' in text

    moved = tmp_path / "elsewhere" / "job.toml"
    write_job_file(spec, moved)
    written = tomllib.loads(moved.read_text(encoding="utf-8"))
    assert written["script"] == str(spec.script), "outside the folder: absolute paths"
    assert load_job_file(moved, {}, ADAPTERS) == spec

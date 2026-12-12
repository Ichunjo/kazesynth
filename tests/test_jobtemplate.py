from __future__ import annotations

from pathlib import Path

import pytest

from kazesynth.adapters import ADAPTERS
from kazesynth.config.jobtemplate import expand, parse_assignments, parse_values, template_queue
from kazesynth.config.project import ProjectConfig
from kazesynth.core.exception import ConfigError
from kazesynth.core.model import EncoderSettings

GLOBAL_PRESETS = {"x265-slow": EncoderSettings(tool="x265", options={"preset": "slow", "crf": 18})}

SHOW = """
[presets.show]
preset = "x265-slow"
options = { crf = 15 }

[jobs.show]
name = "Show - {ep}"
script = "{ep}.py"
queue = "night"
args = { episode = "{ep}", literal = "{{ep}}" }

[[jobs.show.track]]
node = 0
preset = "show"
extra_args = ["--zones", "0,{ep}"]

[[jobs.show.track]]
node = 1
tool = "flac"
output = "audio/{ep}.flac"

[jobs.show.mux]
output = "out/Show - {ep}.mkv"

[[jobs.show.mux.input]]
path = "subs/{ep}.ass"
track = 0
"""


def _project(folder: Path, text: str) -> ProjectConfig:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "kaze.toml").write_text(text, encoding="utf-8")
    project = ProjectConfig.find(folder, GLOBAL_PRESETS)
    assert project is not None
    return project


def _touch(folder: Path, *names: str) -> None:
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("01", ["01"]),
        ("01..03", ["01", "02", "03"]),
        ("1..3", ["1", "2", "3"]),
        ("08..10", ["08", "09", "10"]),
        ("01..02,07, sp", ["01", "02", "07", "sp"]),
        ("v2", ["v2"]),
    ],
)
def test_parse_values(text: str, values: list[str]) -> None:
    assert parse_values(text) == values


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty value"),
        ("01,,02", "empty value"),
        ("03..01", "must not be after its end"),
        ("a..b", "two whole numbers"),
        ("01..", "two whole numbers"),
    ],
)
def test_bad_values(text: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_values(text)


def test_parse_assignments() -> None:
    assert parse_assignments(["ep=01..02", "ver=v2"]) == {"ep": ["01", "02"], "ver": ["v2"]}
    with pytest.raises(ConfigError, match="given twice"):
        parse_assignments(["ep=01", "ep=02"])
    with pytest.raises(ConfigError, match="expected key=values"):
        parse_assignments(["01..12"])


def test_expand_replaces_placeholders_in_every_string(tmp_path: Path) -> None:
    project = _project(tmp_path, SHOW)

    specs = expand(project, "show", {"ep": ["01", "02"]}, GLOBAL_PRESETS, ADAPTERS)

    assert [spec.name for spec in specs] == ["Show - 01", "Show - 02"]
    spec = specs[0]
    folder = tmp_path.resolve()
    assert spec.script == folder / "01.py", "relative paths start at the folder of the project file"
    assert spec.script_args == {"episode": "01", "literal": "{ep}"}
    video, audio = spec.tracks
    assert video.node == 0, "numbers stay numbers"
    assert video.encoder == EncoderSettings(
        tool="x265", options={"preset": "slow", "crf": 15}, extra_args=("--zones", "0,01")
    ), "the project presets are used"
    assert video.output == folder / "out" / "raw" / "show_01_0.hevc", "a muxed track goes next to the MKV"
    assert audio.output == folder / "audio" / "01.flac"
    assert spec.mux is not None
    assert spec.mux.output == folder / "out" / "Show - 01.mkv"
    assert spec.mux.extra_inputs[0].path == folder / "subs" / "01.ass"
    assert template_queue(project.jobs["show"]) == "night"


def test_default_name_uses_the_template_name_and_the_values(tmp_path: Path) -> None:
    project = _project(tmp_path, '[jobs.show]\nscript = "{ep}.py"\n[[jobs.show.track]]\nnode = 0\ntool = "flac"\n')

    (spec,) = expand(project, "show", {"ep": ["01"]}, {}, ADAPTERS)

    assert spec.name == "show_01"
    assert spec.tracks[0].output == tmp_path.resolve() / "show_01_0.flac"


def test_a_single_value_is_used_for_every_job(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        '[jobs.show]\nname = "{ep} {ver}"\nscript = "{ep}.py"\n[[jobs.show.track]]\nnode = 0\ntool = "flac"\n',
    )

    specs = expand(project, "show", {"ep": ["01", "02"], "ver": ["v2"]}, {}, ADAPTERS)

    assert [spec.name for spec in specs] == ["01 v2", "02 v2"]


def test_a_template_without_placeholders_makes_one_job(tmp_path: Path) -> None:
    project = _project(tmp_path, '[jobs.movie]\nscript = "movie.py"\n[[jobs.movie.track]]\nnode = 0\ntool = "flac"\n')

    (spec,) = expand(project, "movie", {}, {}, ADAPTERS)

    assert spec.name == "movie"


@pytest.mark.parametrize(
    ("assignments", "message"),
    [
        ({"ep": ["01"], "ver": ["v1"], "epp": ["01"]}, "has no placeholder epp"),
        ({"ep": ["01", "02"], "ver": ["a", "b"]}, "ep and ver have several values, but only one key can"),
        ({"ver": ["v2"]}, "give values for ep, like ep=01..12"),
    ],
)
def test_bad_assignments(tmp_path: Path, assignments: dict[str, list[str]], message: str) -> None:
    project = _project(
        tmp_path,
        '[jobs.show]\nname = "{ver}"\nscript = "{ep}.py"\n[[jobs.show.track]]\nnode = 0\ntool = "flac"\n',
    )
    with pytest.raises(ConfigError, match=message):
        expand(project, "show", assignments, {}, ADAPTERS)


def test_unknown_template(tmp_path: Path) -> None:
    project = _project(tmp_path, SHOW)
    with pytest.raises(ConfigError, match=r"no job template 'movie' \(known: show\)"):
        expand(project, "movie", {}, GLOBAL_PRESETS, ADAPTERS)


def test_errors_name_the_template_and_the_values(tmp_path: Path) -> None:
    project = _project(tmp_path, '[jobs.show]\nscript = "{ep}.py"\n[[jobs.show.track]]\nnode = 0\ntool = "{ep}"\n')
    with pytest.raises(ConfigError, match=r"\[jobs\] \[show\] \(ep=01\) \[\[track\]\] #1: unknown tool '01'"):
        expand(project, "show", {"ep": ["01"]}, {}, ADAPTERS)


def test_values_are_found_from_files_in_natural_order(tmp_path: Path) -> None:
    project = _project(tmp_path, SHOW)
    _touch(tmp_path, "10.py", "2.py", "01.py", "notes.txt")
    (tmp_path / "3.py").mkdir()  # not a file

    specs = expand(project, "show", {}, GLOBAL_PRESETS, ADAPTERS)

    assert [spec.script_args["episode"] for spec in specs] == ["01", "2", "10"]


def test_found_values_can_be_folders_and_repeat(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        '[jobs.show]\nscript = "{ep}/ep{ep}_{ver}.vpy"\n[[jobs.show.track]]\nnode = 0\ntool = "flac"\n',
    )
    _touch(tmp_path, "01/ep01_v1.vpy", "02/ep02_v2.vpy", "03/ep04_v1.vpy", "01/ep01_v1.py")

    specs = expand(project, "show", {}, {}, ADAPTERS)

    assert [spec.name for spec in specs] == ["show_01_v1", "show_02_v2"], "a placeholder that repeats must match"


def test_found_values_with_an_absolute_script(tmp_path: Path) -> None:
    scripts = tmp_path / "scripts"
    _touch(scripts, "a.py", "b.py")
    text = f"[jobs.show]\nscript = '{scripts.resolve().as_posix()}/{{ep}}.py'\n[[jobs.show.track]]\nnode = 0\n"
    project = _project(tmp_path / "project", text + 'tool = "flac"\n')

    specs = expand(project, "show", {}, {}, ADAPTERS)

    assert [spec.script for spec in specs] == [scripts.resolve() / "a.py", scripts.resolve() / "b.py"]


def test_cannot_find_values(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        '[jobs.a]\nscript = "a.py"\nname = "{ep}"\n[[jobs.a.track]]\nnode = 0\ntool = "flac"\n'
        '[jobs.b]\nscript = "{ep}.py"\nname = "{ver}"\n[[jobs.b.track]]\nnode = 0\ntool = "flac"\n'
        '[jobs.c]\nscript = "ep{ep}.vpy"\n[[jobs.c.track]]\nnode = 0\ntool = "flac"\n',
    )
    with pytest.raises(ConfigError, match="`script` has no placeholder"):
        expand(project, "a", {}, {}, ADAPTERS)
    with pytest.raises(ConfigError, match="give values for ver"):
        expand(project, "b", {}, {}, ADAPTERS)
    with pytest.raises(ConfigError, match=r"no file matches 'ep\*\.vpy'"):
        expand(project, "c", {}, {}, ADAPTERS)

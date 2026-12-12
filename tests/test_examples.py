from pathlib import Path

from kazesynth.adapters import ADAPTERS
from kazesynth.config.jobfile import load_job_file
from kazesynth.config.jobtemplate import expand
from kazesynth.config.presets import load_presets
from kazesynth.config.project import ProjectConfig
from kazesynth.config.settings import Settings
from kazesynth.core.model import JobSpec, OnDone, OnFailure

EXAMPLES = Path(__file__).parent.parent / "examples"
PRESETS = load_presets(EXAMPLES / "config" / "presets")


def _project(folder: str) -> ProjectConfig:
    project = ProjectConfig.find(EXAMPLES / folder, PRESETS)
    assert project is not None
    assert project.path.parent == (EXAMPLES / folder).resolve()
    return project


def _names(specs: list[JobSpec]) -> list[str]:
    return [spec.name for spec in specs]


def test_settings() -> None:
    settings = Settings.load(EXAMPLES / "config" / "settings.toml")

    assert settings.on_failure is OnFailure.STOP
    assert settings.on_done is OnDone.RUNNING
    assert set(settings.tools) == {"mkvmerge", "qaac"}


def test_global_presets() -> None:
    assert set(PRESETS) == {"x265-slow", "flac", "opus"}


def test_single_job() -> None:
    spec = load_job_file(EXAMPLES / "01-single-job" / "ep01.toml", PRESETS, ADAPTERS)

    assert spec.script.is_file()
    assert [track.encoder.tool for track in spec.tracks] == ["x265", "flac"]


def test_movie() -> None:
    spec = load_job_file(EXAMPLES / "02-movie" / "movie.toml", PRESETS, ADAPTERS)

    assert spec.script.is_file()
    assert spec.tracks[0].encoder.options["crf"] == 15
    assert spec.tracks[0].encoder.options["preset"] == "slow"
    assert spec.tracks[2].encoder.options["bitrate"] == 96
    assert spec.mux is not None
    assert len(spec.mux.extra_inputs) == 3
    assert spec.mux.attachments == ((EXAMPLES / "02-movie" / "fonts" / "*").resolve(),)


def test_series_finds_the_episodes_from_the_scripts() -> None:
    specs = expand(_project("03-series"), "show", {}, PRESETS, ADAPTERS)

    assert _names(specs) == ["Show - 01", "Show - 02", "Show - 03"]
    assert all(spec.script.is_file() for spec in specs)
    assert all([track.node for track in spec.tracks] == ["last", "last"] for spec in specs)


def test_pyproject_builds_on_a_global_preset() -> None:
    project = _project("04-pyproject")
    specs = expand(project, "show", {"ep": ["01", "02"]}, PRESETS, ADAPTERS)

    assert _names(specs) == ["Show S2 - 01", "Show S2 - 02"]
    assert specs[1].script_args == {"episode": "02"}
    assert project.bases == {"opus-show": "opus"}
    assert specs[0].tracks[1].encoder.options == {"bitrate": 160, "bitrate-mode": "vbr"}
    assert specs[0].tracks[0].encoder.binary == str(EXAMPLES.resolve() / "04-pyproject" / "tools" / "x265-mod.exe")

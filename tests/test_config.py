from __future__ import annotations

from pathlib import Path

import pytest

from kazesynth.adapters import OptionValue
from kazesynth.config.encoder import parse_option_value
from kazesynth.config.presets import load_presets
from kazesynth.config.project import ProjectConfig
from kazesynth.config.settings import Settings
from kazesynth.core.exception import ConfigError
from kazesynth.core.model import EncoderSettings, OnDone, OnFailure


def test_missing_settings_file_gives_defaults(tmp_path: Path) -> None:
    assert Settings.load(tmp_path / "settings.toml") == Settings()


def test_settings(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text(
        'theme = "nord"\ndefault_python = "C:/vs/python.exe"\non_failure = "continue"\non_done = "paused"\n'
        "max_parallel_jobs = 2\n"
        'keep_awake = false\n[tools]\nx265 = "D:/x265.exe"\n',
        encoding="utf-8",
    )
    settings = Settings.load(path)
    assert settings.theme == "nord"
    assert settings.default_python == Path("C:/vs/python.exe")
    assert settings.on_failure is OnFailure.CONTINUE
    assert settings.on_done is OnDone.PAUSED
    assert settings.max_parallel_jobs == 2
    assert not settings.keep_awake
    assert settings.tools == {"x265": "D:/x265.exe"}


def test_settings_survive_a_save(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    changed = Settings(
        default_python=Path("C:/vs/python.exe"),
        on_failure=OnFailure.CONTINUE,
        on_done=OnDone.PAUSED,
        max_parallel_jobs=2,
        tools={"x265": "D:/x.exe"},
        theme="nord",
        keep_awake=False,
    )
    for settings in (Settings(), changed):
        settings.save(path)
        assert Settings.load(path) == settings


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('on_failure = "explode"', "on_failure"),
        ('on_done = "sleeping"', "on_done"),
        ("max_parallel_jobs = true", "max_parallel_jobs"),
        ("theme = 3", "theme"),
        ('keep_awake = "yes"', "keep_awake"),
        ('colour = "red"', "unknown key"),
        ("[tools]\nx265 = 3", "x265"),
        ("not toml at all [", "settings.toml"),
    ],
)
def test_bad_settings(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "settings.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        Settings.load(path)


def test_presets(tmp_path: Path) -> None:
    (tmp_path / "x265-slow.toml").write_text(
        'tool = "x265"\noptions = { preset = "slow", crf = 15.5, no-sao = true }\nextra_args = ["--aq-mode", "3"]\n',
        encoding="utf-8",
    )
    flac = (tmp_path / "tools" / "flac.exe").as_posix()  # absolute on every OS, unlike "C:/flac.exe"
    (tmp_path / "flac.toml").write_text(f'tool = "flac"\nbinary = "{flac}"\n', encoding="utf-8")

    presets = load_presets(tmp_path)
    assert presets == {
        "flac": EncoderSettings(tool="flac", binary=flac),
        "x265-slow": EncoderSettings(
            tool="x265", options={"preset": "slow", "crf": 15.5, "no-sao": True}, extra_args=("--aq-mode", "3")
        ),
    }


@pytest.mark.parametrize(
    ("binary", "expected"),
    [
        ("bin/x265.exe", "presets/bin/x265.exe"),
        ("./x265.exe", "presets/x265.exe"),
        ("../tools/x265.exe", "tools/x265.exe"),
    ],
)
def test_relative_binary_starts_at_the_presets_folder(tmp_path: Path, binary: str, expected: str) -> None:
    presets_dir = tmp_path / "presets"
    presets_dir.mkdir()
    (presets_dir / "x265.toml").write_text(f'tool = "x265"\nbinary = "{binary}"\n', encoding="utf-8")

    assert load_presets(presets_dir)["x265"].binary == str((tmp_path / expected).resolve())


def test_binary_without_a_folder_is_found_in_path(tmp_path: Path) -> None:
    (tmp_path / "x265.toml").write_text('tool = "x265"\nbinary = "x265-mod"\n', encoding="utf-8")
    assert load_presets(tmp_path)["x265"].binary == "x265-mod"


def test_bad_preset(tmp_path: Path) -> None:
    (tmp_path / "bad.toml").write_text('tool = "x265"\noptions = { zones = [1, 2] }\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="zones"):
        load_presets(tmp_path)


SHOW_PRESET = EncoderSettings(tool="x265", options={"crf": 15}, extra_args=("--no-sao",))
SHOW_TEXT = 'tool = "x265"\noptions = { crf = 15 }\nextra_args = ["--no-sao"]\n'


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("kaze.toml", "[presets.show]\n" + SHOW_TEXT),
        ("pyproject.toml", '[project]\nname = "show"\n[tool.kaze.presets.show]\n' + SHOW_TEXT),
    ],
)
def test_project_config_is_found_in_a_parent_folder(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")
    folder = tmp_path / "season 1" / "ep01"
    folder.mkdir(parents=True)

    assert ProjectConfig.find(folder, {}) == ProjectConfig(
        path=(tmp_path / name).resolve(), presets={"show": SHOW_PRESET}
    )


def test_closest_project_config_wins(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text('[presets.outer]\ntool = "flac"\n', encoding="utf-8")
    inner = tmp_path / "inner"
    inner.mkdir()
    (inner / "pyproject.toml").write_text('[tool.kaze.presets.inner]\ntool = "flac"\n', encoding="utf-8")

    project = ProjectConfig.find(inner, {})
    assert project is not None
    assert project.path == (inner / "pyproject.toml").resolve()
    assert list(project.presets) == ["inner"], "the presets of two projects are not merged"


def test_pyproject_without_kaze_table_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text('[presets.outer]\ntool = "flac"\n', encoding="utf-8")
    inner = tmp_path / "inner"
    inner.mkdir()
    (inner / "pyproject.toml").write_text('[project]\nname = "inner"\n[tool.ruff]\nfix = true\n', encoding="utf-8")

    project = ProjectConfig.find(inner, {})
    assert project is not None
    assert project.path == (tmp_path / "kaze.toml").resolve()


def test_kaze_toml_wins_over_pyproject_in_the_same_folder(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text('[presets.a]\ntool = "flac"\n', encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[tool.kaze.presets.b]\ntool = "flac"\n', encoding="utf-8")

    project = ProjectConfig.find(tmp_path, {})
    assert project is not None
    assert list(project.presets) == ["a"]


def test_project_preset_binary_starts_at_the_project_folder(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.kaze.presets.x265]\ntool = "x265"\nbinary = "tools/x265.exe"\n', encoding="utf-8"
    )
    folder = tmp_path / "season 1"
    folder.mkdir()

    project = ProjectConfig.find(folder, {})
    assert project is not None
    assert project.presets["x265"].binary == str((tmp_path / "tools" / "x265.exe").resolve())


GLOBAL_PRESETS = {
    "x265-slow": EncoderSettings(
        tool="x265", binary="x265-mod", options={"preset": "slow", "crf": 18}, extra_args=("--no-sao",)
    )
}


def test_project_preset_builds_on_a_preset(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text(
        '[presets.x265-slow]\npreset = "x265-slow"\noptions = { crf = 20 }\n'
        '[presets.grain]\npreset = "x265-slow"\noptions = { aq-mode = 3 }\nextra_args = ["--tune", "grain"]\n',
        encoding="utf-8",
    )

    project = ProjectConfig.find(tmp_path, GLOBAL_PRESETS)

    assert project is not None
    assert project.presets == {
        "x265-slow": EncoderSettings(
            tool="x265", binary="x265-mod", options={"preset": "slow", "crf": 20}, extra_args=("--no-sao",)
        ),
        "grain": EncoderSettings(
            tool="x265",
            binary="x265-mod",
            options={"preset": "slow", "crf": 20, "aq-mode": 3},
            extra_args=("--no-sao", "--tune", "grain"),
        ),
    }, "options replace the same options of the base, and extra_args come after the ones of the base"
    assert project.bases == {"x265-slow": "x265-slow", "grain": "x265-slow"}
    assert GLOBAL_PRESETS["x265-slow"].options == {"preset": "slow", "crf": 18}, "the global preset does not change"


def test_project_preset_chain_keeps_file_order(tmp_path: Path) -> None:
    (tmp_path / "kaze.toml").write_text(
        '[presets.c]\npreset = "b"\nextra_args = ["--c"]\n'
        '[presets.b]\npreset = "a"\noptions = { crf = 16 }\n'
        '[presets.a]\npreset = "x265-slow"\noptions = { crf = 14, aq-mode = 3 }\n',
        encoding="utf-8",
    )

    project = ProjectConfig.find(tmp_path, GLOBAL_PRESETS)

    assert project is not None
    assert list(project.presets) == ["c", "b", "a"], "a base can come later in the file"
    assert project.presets["c"] == EncoderSettings(
        tool="x265",
        binary="x265-mod",
        options={"preset": "slow", "crf": 16, "aq-mode": 3},
        extra_args=("--no-sao", "--c"),
    )
    assert project.bases == {"c": "b", "b": "a", "a": "x265-slow"}


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("kaze.toml", '[jobs.show]\nscript = "{ep}.py"\n'),
        ("pyproject.toml", '[tool.kaze.jobs.show]\nscript = "{ep}.py"\n'),
    ],
)
def test_project_job_templates(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")

    project = ProjectConfig.find(tmp_path, {})

    assert project is not None
    assert list(project.jobs) == ["show"]
    assert project.jobs["show"].raw("script") == "{ep}.py", "templates are read when jobs are added"


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("kaze.toml", "jobs = 3", "`jobs` must be a table"),
        ("kaze.toml", "[jobs]\nshow = 3", r"\[jobs\]: `show` must be a table"),
        ("kaze.toml", '[presets.a]\npreset = "nope"', r"unknown preset 'nope' \(known presets: x265-slow\)"),
        ("kaze.toml", '[presets.a]\npreset = "x265-slow"\ntool = "x265"', "either `preset`"),
        ("kaze.toml", '[presets.a]\npreset = "a"', r"\[presets\] \[a\]: unknown preset 'a'"),
        ("kaze.toml", '[presets.a]\npreset = "b"\n[presets.b]\npreset = "a"', r"\[presets\]: .* loop: a -> b -> a"),
        ("kaze.toml", '[presets.a]\npreset = "b"\n[presets.b]\npreset = "no"', r"\[b\]: unknown preset 'no'"),
        ("kaze.toml", 'theme = "nord"', r"kaze.toml: unknown key\(s\) theme"),
        ("kaze.toml", "presets = 3", "`presets` must be a table"),
        ("kaze.toml", '[presets.a]\ntool = "x265"\ncolour = "red"', r"\[presets\] \[a\]: unknown key\(s\) colour"),
        ("kaze.toml", "[presets.a]\noptions = { crf = 15 }", "`tool` is required"),
        ("pyproject.toml", "[tool.kaze]\nqueue = 1", r"pyproject.toml \[tool\] \[kaze\]: unknown key\(s\) queue"),
        ("pyproject.toml", "not toml at all [", "pyproject.toml"),
    ],
)
def test_bad_project_config(tmp_path: Path, name: str, text: str, message: str) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        ProjectConfig.find(tmp_path, GLOBAL_PRESETS)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("true", True),
        ("false", False),
        ("18", 18),
        ("-2", -2),
        ("18.5", 18.5),
        ("slow", "slow"),
        ("True", "True"),
        ("007", "007"),
        ("1e3", "1e3"),
        ("nan", "nan"),
        ("", ""),
    ],
)
def test_parse_option_value(text: str, value: OptionValue) -> None:
    parsed = parse_option_value(text)
    assert parsed == value
    assert type(parsed) is type(value)

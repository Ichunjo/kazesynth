from __future__ import annotations

from pathlib import Path

from kazesynth.core.paths import default_paths


def test_tests_never_use_the_real_folders(isolated_home: Path) -> None:
    paths = default_paths()
    for folder in (paths.config, paths.data, paths.cache, paths.logs):
        assert folder.is_relative_to(isolated_home)
    assert paths.settings_file.is_relative_to(isolated_home)
    assert paths.database.is_relative_to(isolated_home)

"""
Where Kazé keeps its files.

Set ``KAZE_HOME`` to put everything under one folder (used by tests).
"""

import os
from pathlib import Path
from typing import NamedTuple

import platformdirs


class Paths(NamedTuple):
    config: Path
    data: Path
    cache: Path
    logs: Path

    @property
    def settings_file(self) -> Path:
        return self.config / "settings.toml"

    @property
    def presets_dir(self) -> Path:
        return self.config / "presets"

    @property
    def database(self) -> Path:
        return self.data / "kazesynth.db"

    @property
    def lock_file(self) -> Path:
        return self.data / "scheduler.lock"

    @property
    def daemon_file(self) -> Path:
        """How clients reach the process that runs jobs (see ``control.py``)."""
        return self.data / "daemon.json"

    @property
    def daemon_log(self) -> Path:
        """Output of the background process: it has no terminal."""
        return self.logs / "daemon.log"

    def job_logs(self, job_id: int) -> Path:
        return self.logs / f"job-{job_id}"

    def task_log(self, job_id: int, index: int) -> Path:
        return self.job_logs(job_id) / f"task-{index}.log"


def default_paths() -> Paths:
    home = os.environ.get("KAZE_HOME")

    if home:
        root = Path(home)
        return Paths(config=root / "config", data=root / "data", cache=root / "cache", logs=root / "logs")
    dirs = platformdirs.PlatformDirs("kazesynth", appauthor=False)

    return Paths(
        config=dirs.user_config_path,
        data=dirs.user_data_path,
        cache=dirs.user_cache_path,
        logs=dirs.user_log_path,
    )

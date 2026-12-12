"""The global settings file, settings.toml."""

import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from ..core.exception import ConfigError
from ..core.model import OnDone, OnFailure
from .toml_io import Table, TomlValue, dump_toml

SETTINGS_KEYS = {"theme", "default_python", "on_failure", "on_done", "max_parallel_jobs", "keep_awake", "tools"}


class Settings(NamedTuple):
    default_python: Path | None = None
    on_failure: OnFailure = OnFailure.STOP
    on_done: OnDone = OnDone.RUNNING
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
            "on_done": str(self.on_done),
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
        try:
            on_done = OnDone(table.string_or_none("on_done") or OnDone.RUNNING)
        except ValueError:
            raise ConfigError(f"{path}: `on_done` must be one of {', '.join(OnDone)}") from None

        return cls(
            default_python=Path(default_python) if default_python else None,
            on_failure=on_failure,
            on_done=on_done,
            max_parallel_jobs=table.integer("max_parallel_jobs", 0),
            tools=table.str_dict("tools"),
            theme=table.string_or_none("theme"),
            keep_awake=table.boolean_or_none("keep_awake") is not False,
        )

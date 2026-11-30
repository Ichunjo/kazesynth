"""
Import rules between the two packages.

- ``kazesynth_worker`` runs in the user's Python: stdlib and ``vapoursynth`` only.
- ``kazesynth`` runs in the uv tool venv: it must never import ``vapoursynth``.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import kazesynth
import kazesynth_worker


def _imports(package_dir: Path) -> dict[Path, set[str]]:
    found: dict[Path, set[str]] = {}
    for path in package_dir.rglob("*.py"):
        names: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
        found[path] = names
    return found


def test_worker_imports_only_stdlib_and_vapoursynth() -> None:
    allowed = set(sys.stdlib_module_names) | {"vapoursynth", "__future__"}
    for path, names in _imports(Path(kazesynth_worker.__file__).parent).items():
        bad = names - allowed
        assert not bad, f"{path.name} imports {sorted(bad)}"


def test_kazesynth_never_imports_vapoursynth() -> None:
    for path, names in _imports(Path(kazesynth.__file__).parent).items():
        assert "vapoursynth" not in names, f"{path.name} imports vapoursynth"

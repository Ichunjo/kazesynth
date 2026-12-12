"""
The package layers: ``core`` < ``adapters`` < ``config`` < ``store`` < ``run`` < ``ipc`` < ``cli``/``ui``.
A module may only import from its own layer and the layers below it,
so the flat layout cannot creep back and the wire format stays independent of the engine.
"""

import ast
from pathlib import Path

SRC = Path(__file__).parent.parent / "src" / "kazesynth"

LAYERS = ["core", "adapters", "config", "store", "run", "ipc", "cli", "ui"]

ALLOWED = {
    "core": set(),
    "adapters": {"core"},
    "config": {"core", "adapters"},
    "store": {"core", "adapters", "config"},
    "run": {"core", "adapters", "config", "store"},
    "ipc": {"core", "adapters", "config", "store", "run"},
    "cli": set(LAYERS),
    "ui": set(LAYERS),
    "root": set(LAYERS),  # only entry points live at the root
}

# The wire format imports nothing but core.
SPECIAL = {"ipc/control.py": {"core"}}


def layer_of(path: Path) -> str:
    first = path.relative_to(SRC).parts[0]
    return first if first in LAYERS else "root"


def imported_layers(path: Path) -> set[str]:
    """The top-level Kazé packages this file imports, resolved from relative imports too."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = path.relative_to(SRC).parent.parts
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("kazesynth."):
                    found.add(alias.name.split(".")[1])
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None and node.module.startswith("kazesynth."):
                found.add(node.module.split(".")[1])
            elif node.level > 0:
                base = package[: len(package) - (node.level - 1)]
                target = [*base, *node.module.split(".")] if node.module else list(base)
                if target:
                    found.add(target[0])
    return {name for name in found if name != "kazesynth_worker"}


def test_every_module_respects_its_layer() -> None:
    errors: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        layer = layer_of(path)
        allowed = SPECIAL.get(path.relative_to(SRC).as_posix(), ALLOWED[layer] | {layer})
        for target in sorted(imported_layers(path)):
            target_layer = target if target in LAYERS else "root"
            if target_layer not in allowed:
                errors.append(f"{path.relative_to(SRC)} ({layer}) may not import {target} ({target_layer})")
    assert not errors, "\n".join(errors)


def test_no_loose_modules_at_the_root() -> None:
    loose = sorted(path.name for path in SRC.glob("*.py") if path.name not in {"__init__.py", "__main__.py"})
    assert not loose, f"modules at the package root: {loose}"

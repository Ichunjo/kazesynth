"""
Builds the worker zipapp that runs in the user's Python environment.

The zipapp holds only ``kazesynth_worker``.
The worker must not see Kazé's site-packages, so they are never put on the user's ``sys.path``.
"""

import hashlib
import os
import zipfile
from pathlib import Path

import kazesynth_worker

MAIN = b"""
import sys
from kazesynth_worker.__main__ import main
sys.exit(main())
"""
PACKAGE = "kazesynth_worker"


def worker_path(cache_dir: Path) -> Path:
    """
    Return the path of an up-to-date worker zipapp, building it if needed.

    The file name holds a hash of the sources, so a changed worker never reuses a stale archive.
    """
    root = Path(kazesynth_worker.__file__).parent
    files = sorted(path for path in root.rglob("*.py") if "__pycache__" not in path.parts)
    digest = hashlib.sha256(MAIN)

    for path in files:
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")

    target = cache_dir / f"worker-{digest.hexdigest()[:16]}.pyz"
    if target.is_file():
        return target

    cache_dir.mkdir(parents=True, exist_ok=True)

    temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("__main__.py", MAIN)

        for path in files:
            archive.write(path, f"{PACKAGE}/{path.relative_to(root).as_posix()}")

    temporary.replace(target)
    return target

"""
Allow only one Kazé process to run jobs at a time.

Two schedulers on one database would run the same jobs twice.
The OS file lock is released when the process ends, even after a crash, so a stale lock never blocks a start.
"""

import asyncio
import sys
from pathlib import Path
from typing import BinaryIO, Final

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

POLL_INTERVAL: Final = 0.1
"""Seconds between two tries while ``acquire`` waits for the lock."""


class InstanceLock:
    """An OS file lock that only one process can hold."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file: BinaryIO | None = None

    async def acquire(self) -> None:
        # No asyncio.Event can help: the holder is another process.
        while not self.try_acquire():  # ruff: ignore[async-busy-wait]
            await asyncio.sleep(POLL_INTERVAL)

    def try_acquire(self) -> bool:
        """Take the lock without waiting. Returns False if another process holds it."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file = self.path.open("a+b")
        try:
            if sys.platform == "win32":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            return False
        self._file = file
        return True

    def release(self) -> None:
        if self._file is None:
            return
        if sys.platform == "win32":
            self._file.seek(0)
            msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        self._file.close()
        self._file = None

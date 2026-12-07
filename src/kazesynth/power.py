"""
Asks the operating system to stay awake while jobs run.

Only the process that runs jobs calls it.
"""

import ctypes
import os
import subprocess
import sys
from typing import Final

ES_CONTINUOUS: Final = 0x80000000
ES_SYSTEM_REQUIRED: Final = 0x00000001

_inhibitor: subprocess.Popen[bytes] | None = None
"""The child process that keeps macOS or Linux awake, while it runs."""


def hold_awake() -> None:
    """
    Stop the computer from sleeping when idle. The screen can still turn off.

    On Windows, the thread that calls this must also call ``release_awake``.
    """
    global _inhibitor

    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        return

    if _inhibitor is not None:
        return
    try:
        _inhibitor = subprocess.Popen(
            _inhibit_command(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        print(f"Cannot keep the computer awake: {error}", file=sys.stderr)


def release_awake() -> None:
    """Let the computer sleep again."""
    global _inhibitor

    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        return

    inhibitor, _inhibitor = _inhibitor, None
    if inhibitor is not None:
        inhibitor.terminate()
        inhibitor.wait()


def _inhibit_command() -> list[str]:
    """A command that keeps the computer awake until it ends, or until this process ends."""
    pid = str(os.getpid())

    if sys.platform == "darwin":
        return ["caffeinate", "-i", "-w", pid]

    # The child ends with this process, even after a crash.
    return [
        "systemd-inhibit",
        "--what=idle",
        "--who=Kazé",
        "--why=Jobs are running",
        "--mode=block",
        "tail",
        f"--pid={pid}",
        "-f",
        "/dev/null",
    ]

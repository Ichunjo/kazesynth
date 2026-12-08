"""
Asks the OS to stay awake while jobs run, and to shut down when they are done.
Only the job-running process calls it.
"""

import ctypes
import logging
import os
import subprocess
import sys
from typing import Final

SHUTDOWN_DELAY: Final = 60
"""Seconds between the start of a shutdown and the power off. The user can cancel it meanwhile."""
SHUTDOWN_MESSAGE: Final = "Kazé finished its jobs."
SHUTDOWN_UNSUPPORTED: Final = "Kazé can shut the computer down on Windows and Linux only."

ES_CONTINUOUS: Final = 0x80000000
ES_SYSTEM_REQUIRED: Final = 0x00000001

logger: Final = logging.getLogger(__name__)
_inhibitor: subprocess.Popen[bytes] | None = None


def hold_awake() -> None:
    # On Windows, SetThreadExecutionState is per-thread: the caller must also call release_awake.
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
        logger.warning("Cannot keep the computer awake: %s", error)


def release_awake() -> None:
    global _inhibitor

    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        return

    inhibitor, _inhibitor = _inhibitor, None
    if inhibitor is not None:
        inhibitor.terminate()
        inhibitor.wait()


def can_shut_down() -> bool:
    return sys.platform in {"win32", "linux"}


def shutdown_command(platform: str = sys.platform) -> list[str]:
    return (
        ["shutdown", "/s", "/t", str(SHUTDOWN_DELAY), "/c", SHUTDOWN_MESSAGE]
        if platform == "win32"
        else ["shutdown", "-h", f"+{SHUTDOWN_DELAY // 60}", SHUTDOWN_MESSAGE]
    )


def cancel_command(platform: str = sys.platform) -> str:
    return "shutdown /a" if platform == "win32" else "shutdown -c"


def shut_down() -> None:
    subprocess.run(
        shutdown_command(),
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        # The background process has no console: without this flag, Windows would open one.
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def _inhibit_command() -> list[str]:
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

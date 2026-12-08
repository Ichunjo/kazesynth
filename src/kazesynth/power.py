"""
Asks the operating system to stay awake while jobs run, and to shut down when they are done.

Only the process that runs jobs calls it.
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
        logger.warning("Cannot keep the computer awake: %s", error)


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


def can_shut_down() -> bool:
    """True where ``shut_down`` works: Windows and Linux."""
    return sys.platform in {"win32", "linux"}


def shutdown_command(platform: str = sys.platform) -> list[str]:
    """The command that shuts the computer down after ``SHUTDOWN_DELAY``."""
    return (
        ["shutdown", "/s", "/t", str(SHUTDOWN_DELAY), "/c", SHUTDOWN_MESSAGE]
        if platform == "win32"
        else ["shutdown", "-h", f"+{SHUTDOWN_DELAY // 60}", SHUTDOWN_MESSAGE]
    )


def cancel_command(platform: str = sys.platform) -> str:
    """The command that cancels a shutdown, for the messages."""
    return "shutdown /a" if platform == "win32" else "shutdown -c"


def shut_down() -> None:
    """
    Start the shutdown countdown.

    Raises OSError or CalledProcessError when the system refuses.
    The command writes its own error to stderr: the daemon log, or the terminal of ``kaze run``.
    """
    subprocess.run(
        shutdown_command(),
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        # The background process has no console: without this flag, Windows would open one.
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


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

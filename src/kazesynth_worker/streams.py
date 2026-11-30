"""Stream setup, event writing and command reading for the worker."""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from collections.abc import Iterator
from typing import BinaryIO, cast

from .protocol import Command, Event, ExitCode, encode_event

FRAMES_BUFFER_SIZE = 1 << 20
COMMAND_POLL_INTERVAL = 0.05
"""Windows only: how often the worker checks stdin for a command, in seconds."""


def emit(event: Event) -> None:
    """Write one event to stderr in a single call, so lines do not get mixed."""
    data = memoryview(encode_event(event))

    with contextlib.suppress(OSError):
        while data:
            data = data[os.write(2, data) :]
    # The supervisor is gone. There is nobody left to tell.


def install() -> BinaryIO:
    """
    Keep stdout for frame data only, and return the frame stream.
    Everything else goes to stderr.

    """
    sys.stdout.flush()
    frames_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    if sys.platform == "win32":
        import msvcrt

        msvcrt.setmode(frames_fd, os.O_BINARY)

    return os.fdopen(frames_fd, "wb", buffering=FRAMES_BUFFER_SIZE)


def start_command_reader(running: threading.Event, *, exit_on_eof: bool) -> None:
    """
    Read ``pause`` and ``resume`` from stdin in a daemon thread.
    ``running`` is cleared while paused.

    With ``exit_on_eof``, the end of stdin exits the process at once.
    The supervisor holds the only write end, so the OS closes it when the supervisor dies, even if killed.
    Without this, a crashed Kazé would leave encodes running unseen.
    """

    def read() -> None:
        for raw in _stdin_lines():
            match raw.decode("ascii", errors="replace").strip():
                case Command.PAUSE:
                    running.clear()
                case Command.RESUME:
                    running.set()
                case other:
                    print(f"Unknown command: {other!r}", file=sys.stderr)

        if exit_on_eof:
            os._exit(ExitCode.SUPERVISOR_GONE)

    threading.Thread(target=read, name="commands", daemon=True).start()


def _stdin_lines() -> Iterator[bytes]:
    """Yield the lines of stdin until it closes."""
    if sys.platform == "win32":
        # On Windows, a read that waits on a pipe locks the pipe.
        # Other calls on the same pipe then wait too, for example the C runtime's fstat(), which peeks at a pipe.
        # gfortran calls fstat() on stdin when its DLL loads, and numpy loads one (OpenBLAS).
        # So a script that imports numpy hung forever. Here, no read ever waits: the loop checks for data first
        # and reads only the bytes that are already there.
        import _winapi
        import msvcrt

        handle = msvcrt.get_osfhandle(0)
        pending = b""

        while True:
            try:
                # Without a size, it returns (bytes available, bytes left in the message).
                available = cast("int", _winapi.PeekNamedPipe(handle)[0])
            except OSError:
                # The supervisor closed its end, or stdin is not a pipe.
                return
            if not available:
                time.sleep(COMMAND_POLL_INTERVAL)
                continue
            pending += os.read(0, available)
            *lines, pending = pending.split(b"\n")
            yield from lines
    else:
        with os.fdopen(0, "rb", closefd=False) as stdin:
            yield from stdin

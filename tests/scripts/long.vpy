# Test script for runner tests: many small frames, optionally failing mid-way.
#
# Script arguments:
#   frames   number of frames (default 20000)
#   fail_at  frame number that raises an error (default: never)
#   sleep    seconds to wait while loading, like a slow source index (default 0)
#   peek_stdin  Windows only: seconds to keep peeking at stdin while loading (default 0).
#               The C runtime's fstat() does this, for example when numpy loads OpenBLAS.

import time

import vapoursynth as vs

core = vs.core

frames = int(globals().get("frames", "20000"))
fail_at = int(globals().get("fail_at", "-1"))
time.sleep(float(globals().get("sleep", "0")))

peek_seconds = float(globals().get("peek_stdin", "0"))
if peek_seconds:
    import ctypes
    import ctypes.wintypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetStdHandle.restype = ctypes.wintypes.HANDLE
    stdin_handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
    available = ctypes.wintypes.DWORD()
    # Keep peeking, so a peek also happens while the worker's command reader is idle.
    deadline = time.monotonic() + peek_seconds
    while time.monotonic() < deadline:
        kernel32.PeekNamedPipe(stdin_handle, None, 0, None, ctypes.byref(available), None)

clip = core.std.BlankClip(format=vs.YUV420P8, width=64, height=48, length=frames)

if fail_at >= 0:

    def maybe_fail(n: int, f: vs.VideoFrame) -> vs.VideoFrame:
        if n == fail_at:
            raise RuntimeError(f"simulated filter failure at frame {n}")
        return f

    clip = core.std.ModifyFrame(clip, clip, maybe_fail)

clip.set_output(0)

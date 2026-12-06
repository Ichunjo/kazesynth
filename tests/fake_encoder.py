"""
A fake encoder for runner tests.
It reads stdin and writes the byte count to a file.

Options:
  --output PATH        file that receives the number of bytes read
  --chunk-delay SEC    sleep after each 64 KiB chunk (to make the run slow)
  --fail-after BYTES   stop reading after this many bytes and exit with code 7
  --fail-if-exists P   exit with code 8 at once if file P exists
  --annexb-keyint N    read Y4M (4:2:0, 8 bits) and write a fake H.264 stream instead: one access unit
                       per frame, an IDR every N frames, flushed at once so a kill leaves a partial stream.
                       --chunk-delay then sleeps after each frame.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import BinaryIO

SPS_PPS = b"\x00\x00\x00\x01\x67\x88" + b"\x00\x00\x00\x01\x68\x88"
IDR_SLICE = b"\x00\x00\x01\x65\x88"
P_SLICE = b"\x00\x00\x01\x41\x9a"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chunk-delay", type=float, default=0.0)
    parser.add_argument("--fail-after", type=int, default=None)
    parser.add_argument("--fail-if-exists", type=Path, default=None)
    parser.add_argument("--annexb-keyint", type=int, default=None)
    ns = parser.parse_args()

    if ns.fail_if_exists is not None and ns.fail_if_exists.exists():
        print("fake encoder: failure requested by marker file", file=sys.stderr)
        return 8

    stdin = sys.stdin.buffer
    if ns.annexb_keyint is not None:
        return _write_annexb(stdin, ns.output, ns.annexb_keyint, ns.chunk_delay)

    total = 0
    while chunk := stdin.read(65536):
        total += len(chunk)
        if ns.fail_after is not None and total >= ns.fail_after:
            print("fake encoder: simulated failure", file=sys.stderr, flush=True)
            stdin.close()
            ns.output.write_text(str(total))
            return 7
        if ns.chunk_delay:
            time.sleep(ns.chunk_delay)
    ns.output.write_text(str(total))
    print(f"fake encoder: read {total} bytes", file=sys.stderr)
    return 0


def _write_annexb(stdin: BinaryIO, output: Path, keyint: int, delay: float) -> int:
    fields = {token[:1]: token[1:] for token in stdin.readline().split()[1:]}
    frame_bytes = int(fields[b"W"]) * int(fields[b"H"]) * 3 // 2
    frames = 0
    with output.open("wb") as out:
        while stdin.readline().startswith(b"FRAME"):
            if len(stdin.read(frame_bytes)) < frame_bytes:
                break
            # The payload is the frame number in hex: ASCII, so it never looks like a start code.
            slice_nal = SPS_PPS + IDR_SLICE if frames % keyint == 0 else P_SLICE
            out.write(slice_nal + f"{frames:08x}".encode("ascii"))
            out.flush()
            frames += 1
            if delay:
                time.sleep(delay)
    print(f"fake encoder: wrote {frames} frames", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

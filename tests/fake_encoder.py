"""
A fake encoder for runner tests.
It reads stdin and writes the byte count to a file.

Options:
  --output PATH        file that receives the number of bytes read
  --chunk-delay SEC    sleep after each 64 KiB chunk (to make the run slow)
  --fail-after BYTES   stop reading after this many bytes and exit with code 7
  --fail-if-exists P   exit with code 8 at once if file P exists
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chunk-delay", type=float, default=0.0)
    parser.add_argument("--fail-after", type=int, default=None)
    parser.add_argument("--fail-if-exists", type=Path, default=None)
    ns = parser.parse_args()

    if ns.fail_if_exists is not None and ns.fail_if_exists.exists():
        print("fake encoder: failure requested by marker file", file=sys.stderr)
        return 8

    total = 0
    stdin = sys.stdin.buffer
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


if __name__ == "__main__":
    sys.exit(main())

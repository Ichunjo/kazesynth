"""
Starts a worker like Kazé does, prints its PID once it renders, then waits to be killed.

Usage: fake_supervisor.py PYTHON WORKER SCRIPT [--unsupervised]

The worker is paused at once.
A paused worker writes nothing, so only the stdin check can notice that this process died
(a writing worker would also see a broken pipe).
"""

from __future__ import annotations

import subprocess
import sys
import time

from kazesynth_worker.protocol import EventType, decode_line


def main() -> int:
    python, worker, script = sys.argv[1:4]
    command = [python, worker, "render", script, "--node", "0", "--format", "y4m", "--arg", "frames=100000000"]
    if "--unsupervised" not in sys.argv:
        command.append("--supervised")
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdin is not None
    assert process.stderr is not None
    process.stdin.write(b"pause\n")
    process.stdin.flush()
    # Wait until the script is loaded. The worker starts reading commands before it loads
    # the script, so the pause is in effect by then, and it writes no more events.
    for line in process.stderr:
        event = decode_line(line.decode("utf-8", errors="replace"))
        if event is not None and event["type"] == EventType.START:
            break
    print(process.pid, flush=True)
    time.sleep(600)
    return 0


if __name__ == "__main__":
    sys.exit(main())

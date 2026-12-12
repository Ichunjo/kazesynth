"""Helpers to start the worker and read what it writes on stderr."""

import asyncio
import contextlib
import shlex
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kazesynth_worker.protocol import PROTOCOL_VERSION, Event, EventType, NodeInfo, decode_line

from ..core import NodeRef, WorkerError


@dataclass(slots=True)
class WorkerOutput:
    events: list[Event] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)

    def error_message(self) -> str | None:
        for event in self.events:
            if event["type"] == EventType.ERROR:
                return event["message"]
        return None

    @classmethod
    def parse(cls, text: str) -> WorkerOutput:
        output = cls()
        for line in text.splitlines():
            event = decode_line(line)
            if event is None:
                if line.strip():
                    output.logs.append(line)
            else:
                output.events.append(event)
        return output


def check_hello(event: Event) -> None:
    if event["type"] != EventType.HELLO:
        raise WorkerError(f"The worker did not start correctly (first event: {event['type']!r})")
    # ``get``, because this event may come from a worker of another version.
    if event.get("protocol") != PROTOCOL_VERSION:
        raise WorkerError(f"Worker protocol {event.get('protocol')!r} does not match Kazé protocol {PROTOCOL_VERSION}")


async def run_worker(python: Path, worker: Path, *args: str) -> WorkerOutput:
    """
    Run a worker command that writes no frames (``env``, ``probe``), and collect its events.

    Cancelling the coroutine kills the worker.
    """
    try:
        process = await asyncio.create_subprocess_exec(
            python,
            worker,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            **child_process_flags(),
        )
    except OSError as error:
        raise WorkerError(f"Cannot start {python}: {error}") from error

    try:
        _, stderr = await process.communicate()
    except BaseException:
        kill(process)
        await reap(process)
        raise

    returncode = process.returncode
    output = WorkerOutput.parse(stderr.decode("utf-8", errors="replace"))
    if not output.events:
        details = "\n".join(output.logs[-20:])
        raise WorkerError(f"{python} did not run the worker (exit code {returncode}).\n{details}".rstrip())
    check_hello(output.events[0])
    if returncode != 0:
        message = output.error_message() or "\n".join(output.logs[-20:])
        raise WorkerError(f"The worker failed with exit code {returncode} (Python: {python}):\n{message}".rstrip())
    return output


async def probe(
    python: Path,
    worker: Path,
    script: Path,
    args: Mapping[str, str],
) -> tuple[dict[int, NodeInfo], list[str]]:
    """
    Probe a script. Returns its outputs by index and the log lines it printed.

    No timeout: opening a source can build an index, which is slow for big files.
    """
    output = await run_worker(python, worker, "probe", str(script), *script_arg_options(args))
    for event in output.events:
        if event["type"] == EventType.OUTPUTS:
            return {node["index"]: node for node in event["outputs"]}, output.logs

    raise WorkerError("The worker did not report any outputs")


def find_output(outputs: Mapping[int, NodeInfo], node: NodeRef, *, video: bool) -> NodeInfo:
    """
    Return the output that ``node`` names.
    "first" and "last" look only at the video outputs, or only at the audio outputs.
    Raises ValueError with a message for the user when there is no such output.
    """
    if isinstance(node, int):
        if (found := outputs.get(node)) is None:
            raise ValueError(f"Output {node} does not exist. Outputs: {sorted(outputs)}")
        return found

    kind = "video" if video else "audio"
    if not (indexes := [index for index, info in outputs.items() if info["kind"] == kind]):
        raise ValueError(f'There is no {kind} output for node "{node}". Outputs: {sorted(outputs)}')

    return outputs[min(indexes) if node == "first" else max(indexes)]


def format_command(command: Sequence[str]) -> str:
    """A command line for logs, quoted so it can be copied into this platform's shell."""
    return subprocess.list2cmdline(command) if sys.platform == "win32" else shlex.join(command)


def child_process_flags() -> dict[str, Any]:
    """
    Keyword arguments that detach a child from the terminal's Ctrl+C.

    Kazé stops, pauses and kills its children itself, so Ctrl+C must not reach them.
    """
    return (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )


def kill(process: asyncio.subprocess.Process) -> None:
    """Kill a child that is still running, if there is one."""
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()


async def reap(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(OSError):  # a broken pipe is closed too
        await process.communicate()
    await process.wait()


def script_arg_options(args: Mapping[str, str]) -> list[str]:
    options: list[str] = []
    for key, value in args.items():
        options += ["--arg", f"{key}={value}"]
    return options

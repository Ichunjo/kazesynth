"""
The wire format between Kazé clients and the process that runs jobs: JSON objects, one per line, over loopback TCP.
Clients find the process through the connection file (``daemon.json``).

A hello checked against ``CONTROL_VERSION`` opens the connection;
the server then replays the current state as events before it answers requests,
so a reply means the client has the whole state.
"""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, NamedTuple, assert_never, cast

from ..core.events import (
    JobChanged,
    JobPaused,
    LogLine,
    MuxProgress,
    Progress,
    QueueChanged,
    RunEvent,
    SchedulerEvent,
    TaskChanged,
    TaskOutput,
)
from ..core.model import OnDone, OnFailure, QueueRecord, Shutdown, State
from ..core.types import EncoderProgress

type Message = dict[str, Any]

CONTROL_VERSION: Final = 5
"""Bump when a message or an event changes shape."""

HOST: Final = "127.0.0.1"

LINE_LIMIT: Final = 8 << 20
"""Longest message line. A log line from the runner can be up to 4 MiB, and JSON escapes make it longer."""


class ShutdownChanged(NamedTuple):
    """The process that runs jobs will, or will not, shut the computer down when they are done."""

    state: Shutdown


type ControlEvent = SchedulerEvent | ShutdownChanged
"""What a client receives as an event."""


class ControlInfo(NamedTuple):
    """The content of the connection file."""

    pid: int
    """The process that runs jobs. Not the pid of a launcher that started it."""
    port: int
    token: str
    version: int = CONTROL_VERSION
    background: bool = True
    """True for ``kaze daemon``, False for ``kaze run`` in a terminal."""


# Connection file
def write_info(path: Path, info: ControlInfo) -> None:
    """
    Write the connection file in one step, so a client never reads half of it.

    Only the user can read it on Unix: the token lets anyone control the jobs.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{info.pid}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)

    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(info._asdict(), file)

    temp.replace(path)


def read_info(path: Path) -> ControlInfo | None:
    """Read the connection file. None when it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ControlInfo(
            pid=int(data["pid"]),
            port=int(data["port"]),
            token=str(data["token"]),
            version=int(data["version"]),
            background=bool(data["background"]),
        )
    except OSError, ValueError, KeyError, TypeError:
        return None


def remove_info(path: Path, pid: int) -> None:
    """Remove the connection file if process ``pid`` wrote it, not a newer process."""
    info = read_info(path)
    if info is not None and info.pid == pid:
        path.unlink(missing_ok=True)


# Framing
def encode(message: Mapping[str, Any]) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode("ascii") + b"\n"


def decode(line: bytes) -> Message:
    """Raises ValueError when the line is not a JSON object."""
    if isinstance(data := json.loads(line), dict):
        return cast(Message, data)

    raise ValueError(f"expected a JSON object, got {type(data).__name__}")


# Events
def event_to_dict(event: ControlEvent) -> Message:
    match event:
        case JobChanged():
            return {"type": "job", "job_id": event.job_id, "state": event.state, "reason": event.reason}
        case TaskChanged():
            return {
                "type": "task",
                "job_id": event.job_id,
                "index": event.index,
                "state": event.state,
                "reason": event.reason,
            }
        case TaskOutput():
            return {"type": "output", "job_id": event.job_id, "index": event.index, "event": _run_to_dict(event.event)}
        case QueueChanged(queue=queue):
            return {"type": "queue", "queue": queue._asdict()}
        case JobPaused():
            return {"type": "paused", "job_id": event.job_id, "paused": event.paused}
        case ShutdownChanged():
            return {"type": "shutdown", "state": event.state}
        case _:
            assert_never(event)


def event_from_dict(data: Message) -> ControlEvent:
    """Raises ValueError (or KeyError) for an unknown or broken event."""
    match data["type"]:
        case "job":
            return JobChanged(int(data["job_id"]), State(data["state"]), data["reason"])
        case "task":
            return TaskChanged(int(data["job_id"]), int(data["index"]), State(data["state"]), data["reason"])
        case "output":
            return TaskOutput(int(data["job_id"]), int(data["index"]), _run_from_dict(data["event"]))
        case "queue":
            queue = data["queue"]
            return QueueChanged(
                QueueRecord(
                    name=str(queue["name"]),
                    concurrency=int(queue["concurrency"]),
                    on_failure=OnFailure(queue["on_failure"]),
                    on_done=OnDone(queue["on_done"]),
                    paused=bool(queue["paused"]),
                )
            )
        case "paused":
            return JobPaused(int(data["job_id"]), bool(data["paused"]))
        case "shutdown":
            return ShutdownChanged(Shutdown(data["state"]))
        case other:
            raise ValueError(f"unknown event type {other!r}")


def _run_to_dict(event: RunEvent) -> Message:
    match event:
        case Progress(encoder=encoder):
            return {
                "kind": "progress",
                "frame": event.frame,
                "total": event.total,
                "fps": event.fps,
                "encoder": None if encoder is None else encoder._asdict(),
            }
        case MuxProgress():
            return {"kind": "mux", "percent": event.percent}
        case LogLine():
            return {"kind": "log", "source": event.source, "text": event.text}
        case _:
            assert_never(event)


def _run_from_dict(data: Message) -> RunEvent:
    match data["kind"]:
        case "progress":
            encoder = data["encoder"]
            return Progress(
                frame=int(data["frame"]),
                total=int(data["total"]),
                fps=float(data["fps"]),
                encoder=None if encoder is None else EncoderProgress(**encoder),
            )
        case "mux":
            return MuxProgress(int(data["percent"]))
        case "log":
            return LogLine(data["source"], str(data["text"]))
        case other:
            raise ValueError(f"unknown task output kind {other!r}")

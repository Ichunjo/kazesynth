"""The control wire format: events as JSON and the connection file."""

import os
import sys
from pathlib import Path

import pytest

from kazesynth.adapters import EncoderProgress
from kazesynth.core.events import (
    JobChanged,
    JobPaused,
    LogLine,
    MuxProgress,
    Progress,
    QueueChanged,
    TaskChanged,
    TaskOutput,
)
from kazesynth.core.model import OnDone, OnFailure, QueueRecord, Shutdown, State
from kazesynth.ipc.control import (
    ControlEvent,
    ControlInfo,
    ShutdownChanged,
    decode,
    encode,
    event_from_dict,
    event_to_dict,
    read_info,
    remove_info,
    write_info,
)

EVENTS: list[ControlEvent] = [
    JobChanged(1, State.RUNNING),
    JobChanged(2, State.FAILED, "line 1\nline 2 ✓"),
    TaskChanged(1, 0, State.DONE),
    TaskChanged(1, 2, State.CANCELLED, "Cancelled by the user"),
    TaskOutput(1, 0, Progress(frame=10, total=100, fps=23.976, encoder=None)),
    TaskOutput(
        1,
        1,
        Progress(
            frame=50,
            total=100,
            fps=1.5,
            encoder=EncoderProgress(frame=48, total=None, fps=None, bitrate_kbps=1234.5, eta="0:01:02"),
        ),
    ),
    TaskOutput(3, 2, MuxProgress(54)),
    TaskOutput(3, 0, LogLine("encoder", "x265 [info]: é \t tab")),
    QueueChanged(QueueRecord("night", 2, OnFailure.CONTINUE, OnDone.PAUSED, paused=True)),
    JobPaused(4, paused=True),
    JobPaused(4, paused=False),
    ShutdownChanged(Shutdown.ARMED),
    ShutdownChanged(Shutdown.STARTED),
]


@pytest.mark.parametrize("event", EVENTS, ids=lambda event: type(event).__name__)
def test_events_survive_the_wire(event: ControlEvent) -> None:
    line = encode({"event": event_to_dict(event)})
    assert line.endswith(b"\n")
    assert line.count(b"\n") == 1, "one message per line, even with new lines in the text"
    assert event_from_dict(decode(line)["event"]) == event


def test_unknown_event_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown event"):
        event_from_dict({"type": "nope"})


def test_decode_refuses_other_json() -> None:
    with pytest.raises(ValueError, match="JSON object"):
        decode(b"[1, 2]\n")
    with pytest.raises(ValueError, match="Expecting value"):
        decode(b"not json\n")


def test_connection_file(tmp_path: Path) -> None:
    path = tmp_path / "data" / "daemon.json"
    assert read_info(path) is None, "missing file"

    info = ControlInfo(pid=123, port=4567, token="secret", background=False)
    write_info(path, info)
    assert read_info(path) == info
    assert list(path.parent.iterdir()) == [path], "no temporary file is left"
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600

    remove_info(path, pid=999)
    assert path.exists(), "another process's file is kept"
    remove_info(path, pid=123)
    assert not path.exists()


def test_broken_connection_file(tmp_path: Path) -> None:
    path = tmp_path / "daemon.json"
    path.write_text('{"pid": 1}', encoding="utf-8")
    assert read_info(path) is None
    path.write_text("garbage", encoding="utf-8")
    assert read_info(path) is None
    remove_info(path, pid=os.getpid())
    assert path.exists(), "an unreadable file belongs to nobody"

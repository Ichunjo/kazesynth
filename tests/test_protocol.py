from __future__ import annotations

from kazesynth_worker.protocol import (
    EVENT_PREFIX,
    ErrorEvent,
    EventType,
    OutputFormat,
    ProgressEvent,
    StartEvent,
    decode_line,
    encode_event,
)


def test_event_round_trip() -> None:
    raw = encode_event(ProgressEvent(type=EventType.PROGRESS, frame=12, total=100, fps=23.5))
    event = decode_line(raw.decode("ascii").rstrip("\n"))
    assert event == {"type": "progress", "frame": 12, "total": 100, "fps": 23.5}


def test_event_is_one_ascii_line() -> None:
    raw = encode_event(ErrorEvent(type=EventType.ERROR, kind="script", message="é\nnew line", frames=3))
    assert raw.endswith(b"\n")
    assert raw.count(b"\n") == 1, "an event must stay on one line"
    raw.decode("ascii")  # events are pure ASCII

    event = decode_line(raw.decode("ascii").rstrip("\n"))
    assert event == {"type": "error", "kind": "script", "message": "é\nnew line", "frames": 3}


def test_enums_are_sent_as_their_value() -> None:
    raw = encode_event(StartEvent(type=EventType.START, node=0, format=OutputFormat.Y4M, total_frames=10))
    assert b'"type":"start"' in raw
    assert b'"format":"y4m"' in raw

    event = decode_line(raw.decode("ascii").rstrip("\n"))
    assert event is not None
    assert event["type"] == EventType.START


def test_plain_lines_are_not_events() -> None:
    assert decode_line("x265 [info]: something") is None
    assert decode_line("") is None


def test_broken_events_are_not_events() -> None:
    assert decode_line(EVENT_PREFIX + "{not json") is None
    assert decode_line(EVENT_PREFIX + "[1, 2]") is None
    assert decode_line(EVENT_PREFIX + '{"no_type": 1}') is None
    # A native plugin writing in the middle of our line must not crash the reader.
    assert decode_line(EVENT_PREFIX + '{"type":"log","mess plugin noise') is None

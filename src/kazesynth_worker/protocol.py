"""
Wire protocol between the Kazé supervisor and the worker.
Both import it, so it must only use the standard library.

- stdout: frame data (Y4M, WAV or W64).
- stderr: events, one per line, as ``EVENT_PREFIX`` and a JSON object.
  Other lines are plain logs.
- stdin: commands, one per line (see ``Command``).
  With ``render --supervised``, the worker exits when stdin closes, because the supervisor is gone.
"""

from __future__ import annotations

import json
from enum import IntEnum, StrEnum
from typing import Final, Literal, NotRequired, TypedDict, cast

PROTOCOL_VERSION: Final = 2
EVENT_PREFIX: Final = "@@VSENC "
EVENT_PREFIX_BYTES: Final = EVENT_PREFIX.encode("ascii")


class EventType(StrEnum):
    HELLO = "hello"
    ENV = "env"
    OUTPUTS = "outputs"
    START = "start"
    PROGRESS = "progress"
    ERROR = "error"
    DONE = "done"


class Command(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"


class ExitCode(IntEnum):
    OK = 0
    UNEXPECTED = 1
    USAGE = 2
    SCRIPT_ERROR = 3
    BROKEN_PIPE = 4
    SUPERVISOR_GONE = 5


class OutputFormat(StrEnum):
    Y4M = "y4m"
    WAV = "wav"
    W64 = "w64"


type ErrorKind = Literal["usage", "environment", "unexpected", "script", "node", "broken_pipe"]


class HelloEvent(TypedDict):
    """
    The first event of every worker run.

    Never change its shape: the supervisor reads it to detect a worker of another version.
    """

    type: Literal[EventType.HELLO]
    protocol: int
    pid: int


class EnvEvent(TypedDict):
    type: Literal[EventType.ENV]
    python_version: str
    python_executable: str
    vapoursynth_version: str
    vapoursynth_api: str


class VideoProps(TypedDict, total=False):
    """Props of frame 0, as raw VapourSynth values."""

    matrix: int
    """``_Matrix``, an H.273 code."""
    transfer: int
    """``_Transfer``, an H.273 code."""
    primaries: int
    """``_Primaries``, an H.273 code."""
    range: int
    """``_Range``: 0 is limited, 1 is full."""
    chroma_location: int
    """``_ChromaLocation``, the same codes as H.273 (0 is left)."""
    sar_num: int
    """``_SARNum``."""
    sar_den: int
    """``_SARDen``."""


class Zone(TypedDict):
    """A frame range with its own rate control, for the ``--zones`` flag of x264 and x265."""

    start: int
    end: int
    """The last frame of the zone (included)."""
    option: Literal["b", "q"]
    """``b`` multiplies the bitrate. ``q`` forces a QP."""
    value: float


class VideoNodeInfo(TypedDict):
    index: int
    kind: Literal["video"]
    width: int
    height: int
    format: str | None
    """None when the format changes from frame to frame."""
    bits: int | None
    """None when the format changes from frame to frame."""
    fps_num: int
    fps_den: int
    num_frames: int
    has_alpha: bool
    y4m_problem: str | None
    """Why the clip cannot be written as Y4M, or None if it can."""
    props: VideoProps
    """Empty when frame 0 cannot be rendered."""
    zones: list[Zone]
    """From ``KAZE_ZONES`` in the script, sorted by frame. Empty when the script has none."""


class AudioNodeInfo(TypedDict):
    index: int
    kind: Literal["audio"]
    sample_rate: int
    channels: int
    channel_layout: int
    bits: int
    sample_type: Literal["float", "integer"]
    num_samples: int
    num_frames: int


type NodeInfo = VideoNodeInfo | AudioNodeInfo


class OutputsEvent(TypedDict):
    type: Literal[EventType.OUTPUTS]
    outputs: list[NodeInfo]


class StartEvent(TypedDict):
    type: Literal[EventType.START]
    node: int
    format: OutputFormat
    total_frames: int


class ProgressEvent(TypedDict):
    type: Literal[EventType.PROGRESS]
    frame: int
    total: int
    fps: float


class ErrorEvent(TypedDict):
    type: Literal[EventType.ERROR]
    kind: ErrorKind
    message: str
    frames: NotRequired[int]
    """Frames written before the error. Only sent with ``broken_pipe``."""


class DoneEvent(TypedDict):
    type: Literal[EventType.DONE]
    frames: int
    seconds: float


type Event = HelloEvent | EnvEvent | OutputsEvent | StartEvent | ProgressEvent | ErrorEvent | DoneEvent


def encode_event(event: Event) -> bytes:
    """Encode one event as a single ASCII line, ready to write in one call."""
    return EVENT_PREFIX_BYTES + json.dumps(event, separators=(",", ":")).encode("ascii") + b"\n"


def decode_line(line: str) -> Event | None:
    """
    Return the event in a line, or None if the line is not a valid event.

    Only the ``type`` field is checked.
    """
    if not line.startswith(EVENT_PREFIX):
        return None

    try:
        payload = json.loads(line[len(EVENT_PREFIX) :])
    except json.JSONDecodeError:
        return None

    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        return None

    return cast("Event", payload)

"""The data model: job specs, tasks, queues and their states."""

from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Literal, NamedTuple

from .adapters import OptionValue

type NodeRef = int | Literal["first", "last"]
"""An output index, or the first or last output of the kind the encoder needs (video or audio)."""

RAW_FOLDER = "raw"
"""The folder next to the MKV where a muxed job puts its track files by default."""


class State(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskKind(StrEnum):
    AUDIO = "audio"
    VIDEO = "video"
    MUX = "mux"


class OnFailure(StrEnum):
    """What a queue does after a job fails."""

    STOP = "stop"
    CONTINUE = "continue"


class OnDone(StrEnum):
    """The state of a queue after its last job ends."""

    PAUSED = "paused"
    """The queue pauses, so jobs added later wait until you resume it."""
    RUNNING = "running"


class Shutdown(StrEnum):
    """Whether the process that runs jobs shuts the computer down when they are done."""

    OFF = "off"
    ARMED = "armed"
    """It shuts the computer down once a job has run and nothing more can start."""
    STARTED = "started"
    """The shutdown countdown has started. The process exits."""


class EncoderSettings(NamedTuple):
    """One encoder configuration. A preset is a named ``EncoderSettings``."""

    tool: str
    binary: str | None = None
    options: Mapping[str, OptionValue] = {}
    extra_args: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "tool": self.tool,
            "options": dict(self.options),
            "extra_args": list(self.extra_args),
        }
        if self.binary is not None:
            data["binary"] = self.binary
        return data


class TrackMeta(NamedTuple):
    """Track properties for the muxer. None means "let mkvmerge decide"."""

    language: str | None = None
    name: str | None = None
    default: bool | None = None
    forced: bool | None = None

    def to_dict(self) -> dict[str, object]:
        values = {"language": self.language, "name": self.name, "default": self.default, "forced": self.forced}
        return {key: value for key, value in values.items() if value is not None}


class TrackSpec(NamedTuple):
    """One output node of the script, encoded to one file."""

    node: NodeRef
    encoder: EncoderSettings
    output: Path
    meta: TrackMeta = TrackMeta()


class ExtraInput(NamedTuple):
    """A file that goes into the mux without encoding (subtitles, chapters, a source file...)."""

    path: Path
    track: int = 0
    meta: TrackMeta = TrackMeta()
    args: tuple[str, ...] = ()


class MuxSpec(NamedTuple):
    output: Path
    title: str | None = None
    extra_inputs: tuple[ExtraInput, ...] = ()
    extra_args: tuple[str, ...] = ()
    keep_intermediates: bool = True
    chapters: Path | None = None
    attachments: tuple[Path, ...] = ()
    """Files, or patterns with * or ? in the file name. They are expanded just before the mux."""


class JobSpec(NamedTuple):
    """Everything needed to run a job. Presets are already resolved into it."""

    name: str
    script: Path
    tracks: tuple[TrackSpec, ...]
    python: Path | None = None
    script_args: Mapping[str, str] = {}
    mux: MuxSpec | None = None


class FrameRange(NamedTuple):
    """Frames of a video output. ``end`` is the last frame, as in ``KAZE_ZONES``."""

    start: int
    end: int

    def __str__(self) -> str:
        return str(self.start) if self.start == self.end else f"{self.start}-{self.end}"


class TaskRecord(NamedTuple):
    job_id: int
    index: int
    kind: TaskKind
    label: str
    state: State
    reason: str | None = None
    patch: tuple[FrameRange, ...] = ()
    """For a video task: the ranges to encode again. Empty when there is no patch."""


class JobRecord(NamedTuple):
    id: int
    queue: str
    spec: JobSpec
    state: State
    reason: str | None = None


class QueueRecord(NamedTuple):
    name: str
    concurrency: int
    on_failure: OnFailure
    on_done: OnDone
    paused: bool

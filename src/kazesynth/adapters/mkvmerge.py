import re
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from ..model import MuxSpec, TrackMeta

DEFAULT_BINARY = "mkvmerge"
SUCCESS_EXIT_CODES = frozenset({0, 1})
PROGRESS = re.compile(r"^#GUI#progress (\d+)%")


class MuxTrack(NamedTuple):
    path: Path
    meta: TrackMeta
    fps: Fraction | None = None


def find_attachments(entries: Sequence[Path]) -> list[Path]:
    files: list[Path] = []
    for entry in entries:
        if "*" in entry.name or "?" in entry.name:
            found = sorted(path for path in entry.parent.glob(entry.name) if path.is_file())
        else:
            found = [entry] if entry.is_file() else []
        if not found:
            raise ValueError(f"no attachment file found for {entry}")
        files += found

    return list(dict.fromkeys(files))


def build_args(binary: str, spec: MuxSpec, tracks: Sequence[MuxTrack], attachments: Sequence[Path] = ()) -> list[str]:
    args = [binary, "--gui-mode", "--output", str(spec.output)]
    if spec.title is not None:
        args += ["--title", spec.title]
    if spec.chapters is not None:
        args += ["--chapters", str(spec.chapters)]
    for attachment in attachments:
        args += ["--attach-file", str(attachment)]
    args += spec.extra_args
    for track in tracks:
        args += _meta_args(0, track.meta)
        if track.fps is not None:
            # Raw streams may lack timing info. The probed frame rate is always right.
            args += ["--default-duration", f"0:{track.fps.numerator}/{track.fps.denominator}p"]
        args.append(str(track.path))
    for extra in spec.extra_inputs:
        args += _meta_args(extra.track, extra.meta)
        args += extra.args
        args.append(str(extra.path))
    return args


def parse_progress(line: str) -> int | None:
    """Return the percentage of a ``#GUI#progress`` line, else None."""
    match = PROGRESS.match(line)
    return int(match[1]) if match else None


def clean_message(line: str) -> str:
    """Turn ``#GUI#error text`` into ``error: text``; leave other lines unchanged."""
    for kind in ("error", "warning"):
        prefix = f"#GUI#{kind} "
        if line.startswith(prefix):
            return f"{kind}: {line[len(prefix) :]}"
    return line


def _meta_args(track_id: int, meta: TrackMeta) -> list[str]:
    args: list[str] = []
    if meta.language is not None:
        args += ["--language", f"{track_id}:{meta.language}"]
    if meta.name is not None:
        args += ["--track-name", f"{track_id}:{meta.name}"]
    if meta.default is not None:
        args += ["--default-track-flag", f"{track_id}:{'yes' if meta.default else 'no'}"]
    if meta.forced is not None:
        args += ["--forced-display-flag", f"{track_id}:{'yes' if meta.forced else 'no'}"]
    return args

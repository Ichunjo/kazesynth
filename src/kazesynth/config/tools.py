"""Finding encoder and muxer binaries."""

from collections.abc import Mapping

from ..adapters import Adapter, mkvmerge
from ..core.model import JobSpec
from .settings import Settings


def missing_tools(spec: JobSpec, settings: Settings, adapters: Mapping[str, Adapter]) -> list[str]:
    missing: list[str] = []

    for track in spec.tracks:
        adapter = adapters[track.encoder.tool]
        if settings.resolve_binary(adapter.name, adapter.default_binary, track.encoder.binary) is None:
            name = f"{adapter.name} ({track.encoder.binary or settings.tools.get(adapter.name) or 'not in PATH'})"
            if name not in missing:
                missing.append(name)

    if spec.mux is not None and settings.resolve_binary("mkvmerge", mkvmerge.DEFAULT_BINARY) is None:
        missing.append(f"mkvmerge ({settings.tools.get('mkvmerge') or 'not in PATH'})")

    return missing

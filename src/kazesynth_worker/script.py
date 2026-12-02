"""Loading a VapourSynth script and describing its outputs."""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path
from typing import cast

import vapoursynth as vs

from . import y4m
from .protocol import AudioNodeInfo, NodeInfo, VideoNodeInfo, VideoProps, Zone

type Output = vs.VideoOutputTuple | vs.AudioNode

# Frame prop name -> VideoProps key.
FRAME_PROPS = (
    ("_Matrix", "matrix"),
    ("_Transfer", "transfer"),
    ("_Primaries", "primaries"),
    ("_Range", "range"),
    ("_ChromaLocation", "chroma_location"),
    ("_SARNum", "sar_num"),
    ("_SARDen", "sar_den"),
)


def load(path: Path, args: dict[str, str]) -> tuple[dict[int, Output], dict[str, object]]:
    """Run a script the same way vspipe does and return its outputs and its globals."""
    path = path.resolve()
    os.chdir(path.parent)

    sys.path.insert(0, str(path.parent))
    sys.argv = [str(path)]

    vs.clear_outputs()
    namespace = runpy.run_path(str(path), init_globals=dict(args), run_name="__vapoursynth__")

    return vs.get_outputs().copy(), namespace


def describe(index: int, output: Output, zones: list[Zone]) -> NodeInfo:
    """Describe one output node as plain JSON data."""
    if isinstance(output, vs.AudioNode):
        return AudioNodeInfo(
            index=index,
            kind="audio",
            sample_rate=output.sample_rate,
            channels=output.num_channels,
            channel_layout=output.channel_layout,
            bits=output.bits_per_sample,
            sample_type="float" if output.sample_type == vs.FLOAT else "integer",
            num_samples=output.num_samples,
            num_frames=output.num_frames,
        )

    clip = output.clip
    fmt = clip.format
    variable = fmt.id == vs.PresetVideoFormat.NONE
    return VideoNodeInfo(
        index=index,
        kind="video",
        width=clip.width,
        height=clip.height,
        format=None if variable else fmt.name,
        bits=None if variable else fmt.bits_per_sample,
        fps_num=clip.fps.numerator,
        fps_den=clip.fps.denominator,
        num_frames=clip.num_frames,
        has_alpha=output.alpha is not None,
        y4m_problem=y4m.check_clip(clip),
        props=frame_props(index, clip),
        zones=zones,
    )


def frame_props(index: int, clip: vs.VideoNode) -> VideoProps:
    """
    Read the props of frame 0 that the encoders need.

    This renders frame 0.
    If that fails, the props are empty and the error goes to the log.
    The render fails on the same frame later, with the full error.
    """
    try:
        with clip.get_frame(0) as frame:
            props = frame.props.copy()
    except vs.Error as error:
        print(f"Output {index}: cannot read the props of frame 0: {error}", file=sys.stderr)
        return VideoProps()

    found: dict[str, int] = {}
    for name, key in FRAME_PROPS:
        value = props.get(name)
        if isinstance(value, int):
            found[key] = value
    return cast("VideoProps", found)

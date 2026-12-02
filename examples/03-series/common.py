"""
Code that every episode uses.
Kazé runs each episode script in this folder, so the scripts can import this module.
"""

import vapoursynth as vs
from vapoursynth import core


def load(episode: str) -> tuple[vs.VideoNode, vs.AudioNode]:
    """Load the video and the audio of one episode."""
    path = f"src/ep{episode}.mkv"
    return core.bs.VideoSource(path), core.bs.AudioSource(path)


def filter_video(clip: vs.VideoNode) -> vs.VideoNode:
    """Apply the filters that every episode needs."""
    return core.resize.Bicubic(clip, format=vs.YUV420P10)

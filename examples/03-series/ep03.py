"""Episode 03. It has two broken frames, so it needs one more filter."""

from common import filter_video, load
from vapoursynth import core

clip, audio = load("03")
clip = filter_video(clip)
clip = core.std.FreezeFrames(clip, first=[1520], last=[1521], replacement=[1519])

clip.set_output(0)
audio.set_output(1)

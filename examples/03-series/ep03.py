"""Episode 03. It has two broken frames, so it needs one more filter."""

from common import filter_video, load
from vapoursynth import core

src, audio = load("03")
src.set_output(0)  # The source, to compare in a previewer. The job encodes the last video output.

clip = filter_video(src)
clip = core.std.FreezeFrames(clip, first=[1520], last=[1521], replacement=[1519])

clip.set_output(1)
audio.set_output(2)

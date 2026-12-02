# Episode 01: one video output and one audio output.
# Kazé runs the script in its own folder, so relative paths start here.
import vapoursynth as vs
from vapoursynth import core

clip = core.bs.VideoSource("ep01.mkv")
clip = core.resize.Bicubic(clip, format=vs.YUV420P10)
clip.set_output(0)

audio = core.bs.AudioSource("ep01.mkv")
audio.set_output(1)

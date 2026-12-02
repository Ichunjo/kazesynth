"""
One script for every episode.
Kazé gives `args` of the job to the script as variables, like `vspipe --arg episode=01`.
"""

import vapoursynth as vs

core = vs.core

# Kazé sets `episode`. The default is for a preview without Kazé.
episode: str = globals().get("episode", "01")

# Broken frames in some episodes, as (first, last, replacement).
FREEZES = {"07": (1520, 1521, 1519)}

path = f"src/{episode}.mkv"

clip = core.bs.VideoSource(path)
if episode in FREEZES:
    first, last, replacement = FREEZES[episode]
    clip = core.std.FreezeFrames(clip, first=[first], last=[last], replacement=[replacement])
clip = core.resize.Bicubic(clip, format=vs.YUV420P10)
clip.set_output(0)

audio = core.bs.AudioSource(path)
audio.set_output(1)

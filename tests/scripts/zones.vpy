# Test script for KAZE_ZONES.
#
# Outputs:
#   0 = video with zones
#   1 = audio, which never has zones
#   2 = video without zones
#
# The "zones" argument replaces KAZE_ZONES with a Python expression, to test invalid values.

import vapoursynth as vs

core = vs.core

core.std.BlankClip(format=vs.YUV420P8, width=64, height=48, length=100).set_output(0)
core.std.BlankAudio(length=4800).set_output(1)
core.std.BlankClip(format=vs.YUV420P8, width=64, height=48, length=10).set_output(2)

KAZE_ZONES = {0: [(50, 99, {"q": 20}), (0, 9, {"b": 1.5})]}

if (zones := globals().get("zones")) is not None:
    KAZE_ZONES = eval(zones)

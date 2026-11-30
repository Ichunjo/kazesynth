# Test script for the frame props that the probe reads. Only uses the core "std" plugin.
#
# Outputs:
#   0 = 10-bit video with all the props set
#   1 = 8-bit video with none of the props
#   2 = video whose frames cannot be rendered

import vapoursynth as vs

core = vs.core

PROPS = ["_Matrix", "_Transfer", "_Primaries", "_Range", "_ChromaLocation", "_SARNum", "_SARDen"]


def blank(fmt: vs.PresetVideoFormat) -> vs.VideoNode:
    return core.std.BlankClip(format=fmt, width=64, height=48, length=2, fpsnum=24000, fpsden=1001)


tagged = core.std.SetFrameProps(
    blank(vs.YUV420P10),
    _Matrix=9,
    _Transfer=16,
    _Primaries=9,
    _Range=1,
    _ChromaLocation=2,
    _SARNum=4,
    _SARDen=3,
)
tagged.set_output(0)

core.std.RemoveFrameProps(blank(vs.YUV420P8), props=PROPS).set_output(1)


def fail(n: int, f: vs.VideoFrame) -> vs.VideoFrame:
    raise RuntimeError("this frame cannot be rendered")


broken = blank(vs.YUV420P8)
core.std.ModifyFrame(broken, broken, fail).set_output(2)

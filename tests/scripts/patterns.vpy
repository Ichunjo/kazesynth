# Test script for Kazé. Only uses the core "std" plugin.
#
# Script arguments (all optional, strings like vspipe --arg):
#   fmt       video format name, e.g. YUV420P10 (default YUV420P8)
#   width     video width (default 642, which gives padded rows)
#   height    video height (default 10)
#   frames    number of video frames (default 3)
#   abits     audio bits per sample: 16, 24, 32 (default 24)
#   afloat    "1" for 32-bit float audio (default "0")
#   achannels number of audio channels: 1, 2, 3 or 6 (default 2)
#   asamples  number of audio samples (default 10000)
#   noisy     "1" to print to stdout and stderr while loading (default "0")
#
# Outputs: 0 = video, 1 = audio.

import sys

import vapoursynth as vs

core = vs.core

fmt = getattr(vs, globals().get("fmt", "YUV420P8"))
width = int(globals().get("width", "642"))
height = int(globals().get("height", "10"))
frames = int(globals().get("frames", "3"))
abits = int(globals().get("abits", "24"))
afloat = globals().get("afloat", "0") == "1"
achannels = int(globals().get("achannels", "2"))
asamples = int(globals().get("asamples", "10000"))

if globals().get("noisy", "0") == "1":
    print("hello from the script on stdout")
    print("hello from the script on stderr", file=sys.stderr)

PEAK = (1 << core.get_video_format(fmt).bits_per_sample) - 1


def pattern(n: int, f: vs.VideoFrame) -> vs.VideoFrame:
    out = f.copy()
    for plane in range(out.format.num_planes):
        view = out[plane]
        rows, cols = view.shape
        for y in range(rows):
            for x in range(cols):
                view[y, x] = (x * 7 + y * 13 + n * 29 + plane * 101) % (PEAK + 1)
    return out


blank = core.std.BlankClip(format=fmt, width=width, height=height, length=frames, fpsnum=24000, fpsden=1001)
core.std.ModifyFrame(blank, blank, pattern).set_output(0)

LAYOUTS = {
    1: [vs.FRONT_CENTER],
    2: [vs.FRONT_LEFT, vs.FRONT_RIGHT],
    3: [vs.FRONT_LEFT, vs.FRONT_RIGHT, vs.FRONT_CENTER],
    6: [vs.FRONT_LEFT, vs.FRONT_RIGHT, vs.FRONT_CENTER, vs.LOW_FREQUENCY, vs.BACK_LEFT, vs.BACK_RIGHT],
}
audio = core.std.BlankAudio(
    channels=LAYOUTS[achannels],
    bits=32 if afloat else abits,
    sampletype=vs.FLOAT if afloat else vs.INTEGER,
    length=asamples,
    waveform="sine",
    amplitude=0.6,
    frequency=997.0,
)
# A different gain per channel, so a channel-order bug changes the bytes.
audio = core.std.AudioGain(audio, gain=[1.0 - 0.15 * channel for channel in range(achannels)])
audio.set_output(1)

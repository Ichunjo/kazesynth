# A movie with two audio tracks: the main audio and a commentary.
import vapoursynth as vs
from vapoursynth import core

SOURCE = "movie.mkv"

clip = core.bs.VideoSource(SOURCE)
clip = core.std.Crop(clip, top=140, bottom=140)  # Remove the black bars.
clip = core.resize.Bicubic(clip, format=vs.YUV420P10)
clip.set_output(0)

# A negative track number counts the audio tracks only: -1 is the first one.
main_audio = core.bs.AudioSource(SOURCE, track=-1)
main_audio.set_output(1)

commentary = core.bs.AudioSource(SOURCE, track=-2)
commentary.set_output(2)

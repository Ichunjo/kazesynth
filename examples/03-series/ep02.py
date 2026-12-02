"""Episode 02."""

from common import filter_video, load

clip, audio = load("02")
clip = filter_video(clip)

clip.set_output(0)
audio.set_output(1)

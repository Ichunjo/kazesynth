# One episode

The smallest setup is one script and one job file.
You need no presets and no project file, which makes it a good fit for a single episode, a short, or a quick test.

```
01-single-job/
├── ep01.mkv     your source
├── ep01.vpy     the VapourSynth script
└── ep01.toml    the job file
```

## The script

Kazé encodes the outputs of your script, so the script only has to set them.
Here the filtered video is output 0 and the audio is output 1.

```python title="ep01.vpy"
import vapoursynth as vs

core = vs.core

clip = core.bs.VideoSource("ep01.mkv")
clip = core.resize.Bicubic(clip, format=vs.YUV420P10)
clip.set_output(0)

audio = core.bs.AudioSource("ep01.mkv")
audio.set_output(1)
```

Kazé runs the script in its own folder, like `vspipe` does, so a relative path such as `ep01.mkv` starts next to the script.

## The job file

```toml title="ep01.toml"
script = "ep01.vpy"

[[track]]
node = 0
tool = "x265"
options = { preset = "slow", crf = 16 }
language = "jpn"

[[track]]
node = 1
tool = "flac"
language = "jpn"

[mux]
output = "Show - 01.mkv"
```

There is one `[[track]]` for each output you want to encode.
`node` picks the output by its index, and `tool` picks the encoder.
Each entry in `options` becomes a flag of the encoder, so `crf = 16` gives `--crf 16`, and `sao = false` would give `--no-sao`.
[Encoders](../encoders.md#how-options-become-arguments) explains the rules.

`language` is a property of the track in the MKV file.
A track can also have a `name`, and `default` or `forced` flags.

The `[mux]` table asks mkvmerge to put the tracks into one MKV file.
Without it, Kazé only encodes the tracks and stops there.

!!! tip "first and last"

    Instead of an index, `node` can be `"first"` or `"last"`,
    the lowest or highest output of the kind the encoder needs.
    For x265, `"last"` is the last video output; for flac, it is the last audio output.

    This is useful when the outputs move around between scripts,
    for example when some scripts keep the source as output 0 for comparison.

## Running it

In the TUI, `/import` adds the job file to a queue, and the job starts right away.
You could also skip the file entirely, since `/new` builds the same job from the script, step by step.
From the command line, `kaze run ep01.toml` adds the job and runs it in your terminal.

When the job is done, the folder holds the MKV file,
and the two encoded tracks, `ep01_0.hevc` and `ep01_1.flac`, are in a `raw` folder next to it.
Their names come from the job file and the node, unless a track sets its own `output`.
The tracks stay after the mux, so you can check them or [patch a few frames](../fixing.md#patch-frames-of-a-finished-encode) later.
If you do not need them, you can add `keep_intermediates = false` to `[mux]`.

## Next

The full example is [examples/01-single-job](https://github.com/Ichunjo/kazesynth/tree/master/examples/01-single-job).
When you start to repeat the same encoder options in every job, it is time for presets, which [A movie](movie.md) introduces.

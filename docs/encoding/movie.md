# A movie

A movie is still one job, but it usually has more to it than an episode,
such as a main audio track and a commentary, subtitles, the fonts they need, and chapters.

This guide also introduces presets, so that your encoder options live in one place.

```
02-movie/
├── movie.mkv              your source
├── subs/
│   ├── movie.eng.ass
│   └── signs.eng.ass
├── fonts/                 the fonts of the subtitles
├── movie.vpy              the script, with 3 outputs
└── movie.toml             the job file
```

## Several audio tracks

Each `[[track]]` encodes one output, so a movie with two audio tracks
simply has two audio outputs in the script and two audio tracks in the job.

```python title="movie.vpy"
clip.set_output(0)

main_audio = core.bs.AudioSource(SOURCE, track=-1)  # the first audio track
main_audio.set_output(1)

commentary = core.bs.AudioSource(SOURCE, track=-2)  # the second audio track
commentary.set_output(2)
```

Kazé checks that the kind of each output matches the encoder.
If a track gives a video output to flac, the task fails with a message that says so,
instead of sending the wrong data to the encoder.

## Presets

The tracks of this job do not set a `tool`. They use presets instead.

```toml title="movie.toml"
name = "Movie (2024)"
script = "movie.vpy"

[[track]]
node = 0
preset = "x265-slow"
options = { crf = 15 }
language = "jpn"

[[track]]
node = 1
preset = "flac"
language = "jpn"
name = "Japanese"
default = true

[[track]]
node = 2
preset = "opus"
options = { bitrate = 96 }
language = "jpn"
name = "Commentary"
default = false
```

A preset is a small TOML file in the `presets` folder of your [config folder](../configuration/settings.md#where-the-settings-live),
and its file name is its name.
`x265-slow.toml` could look like this.

```toml title="<config>/presets/x265-slow.toml"
tool = "x265"
options = { preset = "slow", crf = 16, aq-mode = 3, psy-rd = 2.0, deblock = "-1:-1", sao = false }
```

A track can still adjust the preset it uses.
Its `options` replace the preset options with the same name, so `crf = 15` above replaces `crf = 16` and keeps everything else.
Its `extra_args` come after the arguments of the preset.

You can also make and edit presets in the TUI, with `/presets`.
Kazé copies the preset into the job when you add it,
so a change to the preset later does not affect jobs that are already queued.
[Presets](../configuration/presets.md) covers the details.

## Track names and flags

`language`, `name`, `default` and `forced` set the properties of a track in the MKV file.
When you leave `default` or `forced` out, mkvmerge decides, as it would without Kazé.

## Subtitles and other files

Files that are already in their final form, such as subtitles, go into `[[mux.input]]` tables.
mkvmerge adds them as they are.

```toml
[[mux.input]]
path = "subs/movie.eng.ass"
language = "eng"
name = "Full subtitles"
default = true
args = ["--sub-charset", "0:UTF-8"]

[[mux.input]]
path = "subs/signs.eng.ass"
language = "eng"
name = "Signs"
forced = true
```

`args` are mkvmerge options for this one file.
The properties apply to one track of the file, chosen with `track`, which is 0 by default.
That matters when the input is another MKV file with several tracks.

Kazé turns `path` into an absolute path, but it passes `args` and `extra_args` to mkvmerge exactly as you wrote them.
For a file, a `[[mux.input]]` is the right place, not a relative path inside `extra_args`.

## Chapters

If you have a chapter file, in XML or in the simple OGM text format, `[mux]` takes it directly.

```toml
[mux]
chapters = "chapters.xml"
```

The example takes the chapters from the source instead.
It adds `movie.mkv` as an input and tells mkvmerge to drop everything else.

```toml
[[mux.input]]
path = "movie.mkv"
args = ["--no-video", "--no-audio", "--no-subtitles", "--no-attachments"]
```

## Fonts and the rest of the mux

```toml
[mux]
output = "Movie (2024).mkv"
title = "Movie"
keep_intermediates = false
attachments = ["fonts/*"]
```

`attachments` lists the files to attach, usually the fonts of the subtitles.
`*` and `?` work in the file name, but not in folder names.
Kazé looks for the files just before the mux, and an entry that matches nothing
makes the mux fail with a message, so a missing font never goes unnoticed.

`title` is the title of the MKV file. With `keep_intermediates = false`,
Kazé deletes the encoded track files once the mux succeeds, so only `Movie (2024).mkv` stays.

## Next

The full example, with the presets it uses, is [examples/02-movie](https://github.com/Ichunjo/kazesynth/tree/master/examples/02-movie).
When you encode many episodes of the same show, writing one job file for each of them gets tedious.
[A whole season](season.md) shows how one job template replaces them all.

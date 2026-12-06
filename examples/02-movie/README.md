# 02 – A movie with presets and subtitles

One job with three encoded tracks, two subtitle files, their fonts and the chapters of the source.
The encoder options come from global presets.

```
02-movie/
├── movie.mkv              your source (not included)
├── subs/                  your subtitles (not included)
│   ├── movie.eng.ass
│   └── signs.eng.ass
├── fonts/                 the fonts of the subtitles (not included)
├── movie.vpy              the script, with 3 outputs
└── movie.toml             the job file
```

## Before you start

Copy the presets of [config/presets](../config/presets) to `<config>/presets`.
[Settings](https://ichunjo.github.io/kazesynth/configuration/settings/#where-the-settings-live) in the documentation says where `<config>` is.
You can also make presets in the TUI, with `/presets`.

## Presets

A preset is a track without `node`: `tool`, `binary`, `options` and `extra_args`.
A track that says `preset = "x265-slow"` gets these keys from `<config>/presets/x265-slow.toml`.

The track can still change the preset:

- `options` replace the preset options with the same name. Here `crf = 15` replaces `crf = 16`.
- `extra_args` come after the arguments of the preset.

Kazé copies the preset into the job when you add it.
If you change the preset later, the queued job does not change.

## Track names and flags

`language`, `name`, `default` and `forced` set the track properties in the MKV.
They work on `[[track]]` and on `[[mux.input]]`.

## Mux inputs

A `[[mux.input]]` is a file that mkvmerge adds without encoding: subtitles, or the tracks and chapters of another MKV.
`args` are mkvmerge options for this file only.
The last input takes only the chapters from `movie.mkv`.

Kazé makes `path` absolute, but it does not change `args` or `[mux] extra_args`.
So for a file, use a `[[mux.input]]`, not a relative path in `extra_args`.

## Chapters and attachments

`attachments = ["fonts/*"]` attaches every file in `fonts/`.
Kazé finds the files just before the mux. If no file matches, the mux fails and says why.
`*` and `?` work in the file name, not in folder names.

For a chapter file, add `chapters = "chapters.xml"` to `[mux]`.
This example takes the chapters from `movie.mkv` instead.

## Run it

```bash
cd examples/02-movie
kaze run movie.toml
```

The folder then has `Movie (2024).mkv`.
The track files are deleted because of `keep_intermediates = false`.

## In the TUI

```bash
cd examples/02-movie
kaze
```

- `/import`, then type `movie.toml`.
- `/presets` lists `x265-slow`, `flac` and `opus`. You can edit them there.
- `/jobs` shows the progress. The job starts by itself.

## Next

[03-series](../03-series) makes the jobs of a whole season from one template.

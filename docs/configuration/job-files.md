# Job files

A job file is a TOML file that describes one job, with the script to run, the outputs to encode, and how to mux them.
You add it with `/import` in the TUI, or with `kaze add` or `kaze run`.

`kaze template ep01.toml` writes a job file that lists every field below in comments, which is often the quickest way to start.
The TUI can also write one for you. The New job screen has a **Save as job file…** button, and `s` in the job list saves an existing job.

Kazé reads every relative path in a job file from the folder of the file itself, not from the folder you run the command in.
An unknown key is an error, so a typo never goes unnoticed.

## Top level

| Key      | Type   | Default            | Meaning                                                      |
| -------- | ------ | ------------------ | ------------------------------------------------------------ |
| `script` | path   | required           | The VapourSynth script.                                      |
| `name`   | string | the file name      | The name of the job in the job list.                         |
| `python` | path   | found by Kazé      | The interpreter that runs the script.                        |
| `args`   | table  | none               | Script arguments, as strings, like `vspipe --arg`.           |
| `track`  | array  | at least one       | The `[[track]]` tables, one for each output to encode.       |
| `mux`    | table  | none               | The `[mux]` table. Without it, Kazé only encodes the tracks. |

When `python` is not set, Kazé looks for a venv next to the script, then uses the last interpreter that worked for that folder, then `default_python`.
[Where Kazé looks](where-kaze-looks.md) gives the full order.

`args` reach the script as variables, so `args = { episode = "01" }` lets the script read `episode`.
The values must be strings.

A job file has no `queue`. You choose the queue when you add the job, with `--queue` or in the TUI.
Only [job templates](projects.md#job-templates) can name a queue.

## `[[track]]`

Each `[[track]]` encodes one output of the script.

| Key          | Type            | Default                        | Meaning                                                           |
| ------------ | --------------- | ------------------------------ | ----------------------------------------------------------------- |
| `node`       | integer or text | required                       | The output index, as in `set_output()`, or `"first"` or `"last"`. |
| `tool`       | text            | required without `preset`      | The encoder, one of `x264`, `x265`, `flac`, `opusenc` or `qaac`.  |
| `preset`     | text            | none                           | A [preset](presets.md) to use instead of `tool` and `binary`.     |
| `binary`     | path or name    | `[tools]`, then `PATH`         | The encoder executable.                                           |
| `options`    | inline table    | none                           | Encoder options. Each one becomes a flag.                         |
| `extra_args` | list of text    | none                           | Encoder arguments, passed unchanged after the options.            |
| `output`     | path            | `<job file name>_<node>.<ext>` | The encoded track file. See below for its folder.                 |
| `language`   | text            | none                           | The language of the track in the MKV, like `jpn`.                 |
| `name`       | text            | none                           | The name of the track in the MKV.                                 |
| `default`    | boolean         | mkvmerge decides               | The default flag of the track.                                    |
| `forced`     | boolean         | mkvmerge decides               | The forced flag of the track.                                     |

`"first"` and `"last"` pick the lowest or highest output of the kind the encoder needs:

- video output for x264 and x265
- audio output for the audio encoders

With a script that has video on outputs 0 and 1 and audio on output 2, `node = "last"` gives output 1 to x265 and output 2 to flac.

`options` values can be text, numbers or booleans. `crf = 16` gives `--crf 16`, and `sao = false` gives `--no-sao`.
[Encoders](../encoders.md#how-options-become-arguments) explains the rules for each tool.
For anything that does not fit in `options`, `extra_args` takes the raw arguments, such as `["--qpfile", "ep01.qp"]`.

A track uses either a `preset` or its own `tool` and `binary`.
With a preset, the track's `options` replace the preset options with the same name,
and its `extra_args` come after those of the preset.

A `binary` with a folder in it, like `tools/x265.exe`, is a path from the folder of the job file.
A bare name, like `x265-mod`, is looked up in your `PATH`.

The default `output` has the extension of the encoder:

- `.hevc` for x265
- `.264` for x264
- `.flac`
- `.opus`
- `.m4a` for qaac

Without `output`, the folder of the track depends on the mux.
When the job has a `[mux]` table, the track goes into a `raw` folder next to the MKV file,
so the folder of the MKV only holds finished files.
Without a mux, the track file is the result, and it goes next to the job file.
A track with its own `output` is always written there.

## `[mux]`

The `[mux]` table asks mkvmerge to put the encoded tracks into one MKV file,
in the order of the `[[track]]` tables, followed by the `[[mux.input]]` files.

| Key                  | Type          | Default  | Meaning                                                            |
| -------------------- | ------------- | -------- | ------------------------------------------------------------------ |
| `output`             | path          | required | The MKV file. Kazé makes its folder if needed.                     |
| `title`              | text          | none     | The title of the MKV file.                                         |
| `keep_intermediates` | boolean       | `true`   | Keep the encoded track files after the mux.                        |
| `chapters`           | path          | none     | A chapter file, in XML or OGM text.                                |
| `attachments`        | list of paths | none     | Files to attach, usually fonts. `*` and `?` work in the file name. |
| `extra_args`         | list of text  | none     | mkvmerge arguments for the whole file, passed unchanged.           |
| `input`              | array         | none     | The `[[mux.input]]` tables.                                        |

With `keep_intermediates = false`, Kazé deletes the track files once the job succeeds,
and then removes their folder if it is empty, such as the default `raw` folder.
This saves disk space, but a job without its video file cannot be [patched](../fixing.md#patch-frames-of-a-finished-encode) later.

Kazé expands `attachments` just before the mux.
The patterns only work in the file name, so `fonts/*` works but `*/font.ttf` does not.
Each entry must match at least one file, otherwise the mux fails and says which entry matched nothing.

## `[[mux.input]]`

Each `[[mux.input]]` is a file that mkvmerge adds as it is, without encoding,
such as subtitles, or tracks and chapters from another MKV file.

| Key        | Type         | Default          | Meaning                                                     |
| ---------- | ------------ | ---------------- | ----------------------------------------------------------- |
| `path`     | path         | required         | The file to add.                                            |
| `track`    | integer      | `0`              | The track ID in this file that gets the properties below.   |
| `args`     | list of text | none             | mkvmerge options for this file only.                        |
| `language` | text         | none             | The language of the track.                                  |
| `name`     | text         | none             | The name of the track.                                      |
| `default`  | boolean      | mkvmerge decides | The default flag of the track.                              |
| `forced`   | boolean      | mkvmerge decides | The forced flag of the track.                               |

Kazé makes `path` absolute, but it passes `args` and `[mux] extra_args` exactly as you wrote them.
So a file always goes in a `[[mux.input]]`, never as a relative path inside `extra_args`.
[A movie](../encoding/movie.md#subtitles-and-other-files) shows a few common cases.

## A complete example

```toml
name = "Movie (2024)"
script = "movie.vpy"

[[track]]
node = 0
preset = "x265-slow"
options = { crf = 15 }
language = "jpn"

[[track]]
node = 1
tool = "flac"
language = "jpn"
name = "Japanese"
default = true

[mux]
output = "Movie (2024).mkv"
title = "Movie"
keep_intermediates = false
chapters = "chapters.xml"
attachments = ["fonts/*"]

[[mux.input]]
path = "subs/movie.eng.ass"
language = "eng"
default = true
args = ["--sub-charset", "0:UTF-8"]
```

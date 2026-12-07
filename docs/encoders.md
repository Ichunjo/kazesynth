# Encoders

Kazé pipes the frames of your script straight into the encoder, so no intermediate file is written.
Video goes to x264 and x265 as Y4M. Audio goes to flac as W64, and to opusenc and qaac as WAV.

| Tool      | Encodes | Input | Track file | Default program |
| --------- | ------- | ----- | ---------- | --------------- |
| `x264`    | video   | Y4M   | `.264`     | `x264`          |
| `x265`    | video   | Y4M   | `.hevc`    | `x265`          |
| `flac`    | audio   | W64   | `.flac`    | `flac`          |
| `opusenc` | audio   | WAV   | `.opus`    | `opusenc`       |
| `qaac`    | audio   | WAV   | `.m4a`     | `qaac64`        |

mkvmerge is not an encoder, but Kazé calls it for the `[mux]` of a job.
[Where Kazé looks](configuration/where-kaze-looks.md#encoders) explains how each program is found.

## Getting the programs

Kazé runs each encoder as its own program instead of going through ffmpeg.
This way, you can use the latest version of each encoder, or a build of your own,
while the encoders inside ffmpeg are often older.
The options are also those of the official programs,
which are the ones that guides such as the [JET guide](https://jaded-encoding-thaumaturgy.github.io/JET-guide/master/encoding/x265/) describe.

| Program  | Where to get it                                                                                               |
| -------- | ------------------------------------------------------------------------------------------------------------- |
| x264     | [VideoLAN](https://www.videolan.org/developers/x264.html), `winget` or the package of your Linux distribution |
| x265     | [MulticoreWare](https://github.com/Multicorewareinc/x265) on GitHub[^x265-8bit]                               |
| flac     | [Xiph.org](https://xiph.org/flac/download.html), `winget` or the package of your Linux distribution           |
| opusenc  | the `opus-tools` package of your Linux distribution[^opusenc]                                                 |
| qaac     | [nu774 on GitHub](https://github.com/nu774/qaac), with [QTFiles](https://github.com/AnimMouse/QTFiles)        |
| mkvmerge | [MKVToolNix](https://mkvtoolnix.download/downloads.html)                                                      |

[^x265-8bit]: The official builds of x265 only encode 8-bit video.
[^opusenc]: The Windows builds are outdated, and the package of your distribution may be old.

For a 10-bit x265, or opusenc on Windows,
[muxtools-binaries](https://github.com/Vodes/muxtools-binaries/releases) has builds of x264, x265, flac and opusenc
for Windows, macOS and Linux.

qaac uses the AAC encoder of Apple, so it needs Apple's CoreAudioToolbox libraries, which it does not ship.
QTFiles provides them without installing iTunes:
you extract its `QTfiles64` folder next to `qaac64.exe`.

Kazé works with any build that reads its input from the standard input, as the official programs do.
Community mods of x264 and x265 are best avoided, though, because they are known to be buggy and to add artifacts to the video.

### Building your own

Since Kazé only needs the program, building an encoder yourself is a good way to stay up to date.

## How options become arguments

The `options` of a track or a preset are a short way to write encoder flags.
Each key becomes a flag, and its value follows it.

```toml
options = { preset = "slow", crf = 16, aq-mode = 3, sao = false }
# gives --preset slow --crf 16 --aq-mode 3 --no-sao
```

For options Kazé knows, the value is written the way the encoder expects it.
A boolean gives `--name` when true and, when the encoder has one, `--no-name` when false.
A few options have their own form. flac's `compression-level = 8` gives `--compression-level-8`,
and opusenc's `bitrate-mode = "vbr"` gives `--vbr`.

For options Kazé does not know, `true` gives the bare flag, `false` gives nothing,
and any other value gives `--key value`.
A key that already starts with `-` is used as it is, which lets you write short flags.

`extra_args` take everything else, as a list of raw arguments.
They come after the options, so for most encoders they win when both set the same thing.

The Presets screen of the TUI lists the options Kazé knows for each tool, with a short help for each.
A new preset starts with the recommended options of its tool, which aim at high quality rather than speed.

You can change or unset any of them.

## Flags added for x264 and x265

Kazé reads the frame properties of frame 0 of the video output and adds the matching flags,
so the stream carries the right color information without any extra work.

| Flag                        | From                                                     |
| --------------------------- | -------------------------------------------------------- |
| `--output-depth`            | the bit depth of the clip                                |
| `--colormatrix`             | `_Matrix`                                                |
| `--transfer`                | `_Transfer`                                              |
| `--colorprim`               | `_Primaries`                                             |
| `--range`                   | `_Range` (`tv`/`pc` for x264, `limited`/`full` for x265) |
| `--input-range` (x264 only) | `_Range`                                                 |
| `--chromaloc`               | `_ChromaLocation`                                        |
| `--sar`                     | `_SARNum` and `_SARDen`                                  |

A flag you set yourself always wins, in `options` or in `extra_args`.
`-D` counts as `--output-depth`, and if you set `--input-range` for x264, Kazé leaves out `--range` as well.

When a property is missing or unspecified, Kazé sends nothing for it.
It never guesses, so the encoder falls back to its own defaults.

### Zones

A script can give some frame ranges their own rate control, for example more bitrate for a hard scene, with a `KAZE_ZONES` variable.
Kazé sends the zones to x264 and x265 as `--zones`.

```python
# A list applies to every video output.
KAZE_ZONES = [
    (1200, 1450, {"b": 1.5}),  # 1.5 times the bitrate
    (30000, 30200, {"q": 14}),  # a fixed QP of 14
]

# A dict sets the zones of each output.
KAZE_ZONES = {0: [(1200, 1450, {"b": 1.5})]}
```

Each zone is `(start, end, {"b": number})` or `(start, end, {"q": integer})`, and `end` is the last frame of the zone.
The frame numbers are those of the output, after any trim in the script.
Zones must not overlap, but their order does not matter.

Keeping the zones in the script has two advantages:

- They stay next to the filtering they belong to
- Kazé can move them when you [continue an encode](fixing.md#continue-a-stopped-encode), which it cannot do with a `--zones` flag of your own.

Kazé reads the zones when the job starts, so a change to the script applies to the next run.
An invalid zone fails the job with a message, before the encode starts.

A `--zones` that you set yourself wins over `KAZE_ZONES`.

### What the video must look like

Y4M carries one format for the whole clip, so the video output must have a constant format,
size and frame rate, in integer YUV or gray.
If it does not, the task fails and says why.

An alpha channel attached to the output is ignored.

## Audio encoders

Kazé does not convert audio.
The encoder receives the sample type, bit depth and channels of the audio output as they are,
so the script provides a format the encoder accepts.
Each audio output is one track, so a second audio track means a second output in the script and a second `[[track]]` in the job.

**flac** starts with `compression-level`, 8 in new presets, because flac applies its arguments from left to right.
The other options, such as `blocksize` or `apodization`, then adjust what the level chose.
New presets also turn on `verify`.

**opusenc** takes a `bitrate` in kbit/s, 192 in new presets, and a `bitrate-mode` of `vbr`, `cvbr` or `hard-cbr`.
`tune` can be `music` or `speech`; when unset, opusenc detects it.

**qaac** has four rate modes, `tvbr` (127 in new presets), `cvbr`, `abr` and `cbr`.
Only one of them should be set. New presets also set `no-delay`.

Kazé always passes `--ignorelength` to opusenc and qaac, because a long WAV stream cannot state its real size.

## mkvmerge

For the mux, Kazé calls mkvmerge with the output, the title, the chapters and the attachments, then your `[mux] extra_args`,
then the encoded tracks in the order of the `[[track]]` tables, and finally each `[[mux.input]]` file with its own `args`.

Video tracks also get their frame rate from the script, so the MKV file has the right timing
even though the encoders write raw streams.

mkvmerge reports warnings with exit code 1.
Kazé counts that as a success, and the warnings appear in the log of the mux task.

# Kazé

<div align="center">
  <img src="https://raw.githubusercontent.com/Ichunjo/kazesynth/refs/heads/master/assets/home.svg" height="500"/>

A lightweight terminal UI for queuing and managing VapourSynth encode jobs.
</div>

## Installation

```bash
uv tool install --python 3.15 kazesynth
```

## How it works

Kazé lives in its own tool environment, so you do not have to install it next to VapourSynth.
To read a script, it starts a small worker with your Python (3.12 or newer), straight from its cache.

A single process runs the jobs, and both the TUI and the CLI talk to it.
It can work in the background, which lets your encodes continue after you close the terminal.
The TUI starts it this way when needed, and so does `kaze run --background`.
A plain `kaze run` does the work right in your terminal instead.

## Examples

The [examples](https://github.com/Ichunjo/kazesynth/tree/master/examples) folder has small projects, from one job file to a whole season with a job template.
Each one has a README that explains its files.

## TUI

```bash
kaze
```

## Job files and CLI

- `kaze template ep01.toml` writes a job file with comments that list every field.
- `kaze template kaze.toml` writes a project file with comments that list every field of presets and job templates (see [Job templates](#job-templates)).

See [01-single-job](https://github.com/Ichunjo/kazesynth/tree/master/examples/01-single-job) and [02-movie](https://github.com/Ichunjo/kazesynth/tree/master/examples/02-movie) for full projects.

### Example

```toml
script = "ep01.vpy"

[[track]]
node = "last" # the last video output; or an index, as in set_output()
preset = "x265-slow" # from <config>/presets/x265-slow.toml
options = { crf = 16 } # optional: replaces crf from the preset

[[track]]
node = "first" # the first audio output
tool = "flac"

[mux]
output = "Episode 01.mkv"
chapters = "chapters.xml" # optional: XML or OGM text
attachments = ["fonts/*"] # optional: files to attach; * and ? work in the file name
```

### CLI

```bash
kaze run ep01.toml          # add the job and run the queue until it is idle
kaze run --background       # the same, in a background process
kaze add ep02.toml --queue night
kaze jobs
kaze cancel 3
kaze retry 3                # done tasks are skipped
kaze continue 3             # like retry, but keeps the video already encoded
kaze patch 3 1200-1450      # encode frames 1200 to 1450 again, then mux again
kaze stop                   # stop the process that runs jobs
```

`kaze --help` lists all the commands.

In the TUI, `/import` adds a job file. It asks for the file, then for the queue, like `kaze add FILE --queue NAME`.

The settings live in `<config>/settings.toml`.
`<config>` is the user config folder that [platformdirs](https://platformdirs.readthedocs.io) gives for `kazesynth`:

| OS      | `<config>`                                             |
| ------- | ------------------------------------------------------ |
| Windows | `%LOCALAPPDATA%\kazesynth`                             |
| macOS   | `~/Library/Application Support/kazesynth`              |
| Linux   | `$XDG_CONFIG_HOME/kazesynth`, or `~/.config/kazesynth` |

To keep all Kazé files in one folder, set `KAZE_HOME`. Then `<config>` is `$KAZE_HOME/config`.

## Job templates

A project file can also have job templates, so you do not write one job file for each episode.
A job template is a job file in a `[jobs.<name>]` table, with `{name}` placeholders in its strings.
`kaze template kaze.toml` writes a project file with comments to start from.

### Example

```toml
# kaze.toml
[jobs.show]
name = "Show - {ep}"
script = "ep{ep}.py"
queue = "night" # optional: the queue for these jobs
# args = { episode = "{ep}" } # for one script that gets the episode as an argument

[[jobs.show.track]]
node = 0
preset = "x265-show"

[jobs.show.mux]
output = "out/Show - {ep}.mkv"
```

```bash
kaze add show ep=01..12        # 12 jobs; "01" sets the zero padding
kaze add show ep=01..03,07,SP  # ranges and values can mix
kaze add show ep=01..12 ver=v2 # a key with one value gives it to every job
kaze add show                  # find ep from the files that match script
kaze run show ep=05            # kaze run accepts the same items
```

- `kaze add` and `kaze run` look for templates in the project of the current folder.
  You can mix job files and templates in one command.
- Without values, Kazé finds them from the files that match `script`, in natural order (`2` before `10`).
  A placeholder matches any text, so use a pattern that only matches episode scripts: `ep{ep}.py` or `{ep}/main.py`, not `{ep}.py` next to `common.py`.
- Every placeholder needs values, and every key must be a placeholder of the template. A typo is an error.
- Without `name`, a job is named after the template and its values, like `show_01`.
- The queue is `--queue`, then the `queue` of the template, then the default queue.
- `{{` and `}}` give literal braces.
- The values are copied into each job when you add it, like presets.

In the TUI, `/batch` shows the jobs of a template before it adds them, and you can skip the ones you do not want.

## Project presets

A project can have its own presets.
You write them in a `kaze.toml` file, or in the `[tool.kaze.presets.<name>]` tables of `pyproject.toml`:

```toml
# kaze.toml
[presets.x265-show]
tool = "x265"
options = { crf = 15, preset = "slower" }
```

A project preset can build on a global preset, like a job track can:

```toml
[presets.x265-slow]
preset = "x265-slow" # the global preset with the same name, or any other global preset
options = { crf = 20 } # replaces only crf
```

`options` replace the options with the same name and `extra_args` come after the arguments of the global preset.
The base must be a global preset, not another project preset.
A change to the global preset also changes the project presets built on it.

- Project presets are copied into the job when you add it, like global presets. Editing the file later does not change queued jobs.
- The TUI uses the project of the folder you open it in, for `/presets` and `/new`.
  `/presets` shows where each preset comes from, and you can copy a project preset to a global preset there.

  To change or delete a project preset, you must edit the file. Kazé never writes to it.

See [03-series](https://github.com/Ichunjo/kazesynth/tree/master/examples/03-series) for a `kaze.toml` project and [04-pyproject](https://github.com/Ichunjo/kazesynth/tree/master/examples/04-pyproject) for a `pyproject.toml` project.

## Where Kazé looks

| What           | Where                                                                                                                        |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Python         | `python` in the job, a `.venv` or `venv` next to the script or in a parent, the last one used there, then `default_python`   |
| Encoder binary | `binary` in the track or preset, then `[tools]` in the settings, then PATH                                                   |
| Presets        | the project file, then `<config>/presets`                                                                                    |
| Project file   | the folder of the job file (the current folder for templates and the TUI), then parents; `kaze.toml` before `pyproject.toml` |
| Relative paths | the folder of the file that has them: the job file, the preset or the project file                                           |
| Script paths   | the folder of the script, because Kazé runs the script there                                                                 |

A `binary` with a folder part, like `tools/x265.exe`, is a path.
A name without a folder, like `x265-mod`, is found in PATH.
In the TUI, Settings lists each tool and shows whether Kazé can find it.

## Flags added for x264 and x265

Kazé reads the props of frame 0 and adds these flags:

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

- A flag you set yourself always wins. `-D` counts as `--output-depth`.
- A missing or unspecified prop sends nothing. Kazé never guesses.
- If you set `--input-range` for x264, Kazé does not send `--range` either.

### Zones

A script can give frame ranges their own rate control with a `KAZE_ZONES` variable.
Kazé sends them to x264 and x265 as `--zones`.

```python
# A list applies to all video outputs.
KAZE_ZONES = [
    (1200, 1450, {"b": 1.5}),  # 1.5 times the bitrate
    (30000, 30200, {"q": 14}),  # a fixed QP of 14
]

# A dict sets the zones of each output.
KAZE_ZONES = {0: [(1200, 1450, {"b": 1.5})]}
```

- Each zone is `(start, end, {"b": number})` or `(start, end, {"q": integer})`.
  `end` is the last frame of the zone.
- The frame numbers are those of the output, after any trim in the script.
- Zones must not overlap. Their order does not matter.
- Kazé reads the zones when the job starts, so a change to the script applies to the next run.
- An invalid zone fails the job with a message, before the encode starts.
- A `--zones` that you set yourself wins.

## Continue a stopped encode

Retry (`r` in the TUI, `kaze retry`) encodes the unfinished tasks from the start.
Continue (`R` in the TUI, `kaze continue`) keeps the video that x264 or x265 already encoded, and encodes the rest.
Both work on cancelled and failed jobs, and on jobs stopped when Kazé closed.

- Kazé cuts the partial video before its last IDR frame. It encodes the rest into `<name>.part1.<ext>` next to the output.
  When the encode finishes, Kazé joins the parts into the output and deletes them.
- Continue needs IDR frames, so an encode with open GOPs cannot continue.
  x265 uses open GOPs unless `open-gop` is false, as in new presets.
- These flags count frames from the start of the clip, so they block continue:
  `--qpfile`, your own `--zones`, `--pass`, `--stats`, `--seek`, `--frames`, `--tcfile-in` (x264),
  and `--zonefile`, `--dhdr10-info`, `--dolby-vision-rpu`, `--analysis-load`, `--analysis-save`, `--field`, `--interlace` (x265).
  `KAZE_ZONES` works. Kazé moves the zones to the new start.
- Kazé checks that the script has the same number of frames. It cannot see other changes, so do not change the script before you continue.
- Audio tasks and the mux start again from the beginning.
- The join writes a new copy of the video before it replaces the output. You need that much free disk space.
- A retry, or a change to the job, encodes again from frame 0 and deletes the old parts.

## Patch frames of a finished encode

A patch encodes a few frame ranges of a job again, then runs the mux again.
You can use it to fix a short part of a long encode. Change the script, then patch the frames that changed.

```bash
kaze patch 3 1200-1450 30000-30200   # P in the TUI
```

- `end` is the last frame, as in `KAZE_ZONES`. `1200` alone is one frame.
- Each range grows to the IDR frames around it. The task log shows the frames that Kazé encodes again.
- The video changes only when the whole patch succeeds. Retry or continue runs a failed patch again.
- Patch has the same limits as continue.
  It also needs the encoded video file, so it does not work with `keep_intermediates = false`.
- The script must keep the same number of frames.

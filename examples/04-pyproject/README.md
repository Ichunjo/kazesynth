# 04 – A Python project with `pyproject.toml`

A show in a uv project.
The project has its own venv with VapourSynth, its own x265 build, and one script for every episode.

```
04-pyproject/
├── pyproject.toml   the Python project, and [tool.kaze] with presets and a job template
├── main.py          one script for every episode
├── .venv/           made by uv sync (not included)
├── tools/
│   └── x265-mod.exe your x265 build (not included)
└── src/             your sources: 01.mkv, 02.mkv, ... (not included)
```

## Set up

```bash
cd examples/04-pyproject
uv sync              # makes .venv with VapourSynth
```

## The Python that runs the script

The job has no `python` key.
So Kazé uses the `.venv` folder next to the script, or in a parent folder.
You do not need `default_python` in the settings for this project.

## `[tool.kaze]`

`[tool.kaze]` in [`pyproject.toml`](pyproject.toml) works like a `kaze.toml` file.
Use it when the folder is already a Python project, so you keep one file.

It shows two kinds of project presets:

- `x265-mod` is a full preset with its own `binary`.
  `tools/x265-mod.exe` starts at the folder of `pyproject.toml`, not at the current folder.
- `opus-show` builds on the global preset `opus` and replaces only `bitrate`.
  It needs `opus.toml` from [config/presets](../config/presets) in `<config>/presets`.

A project preset can only build on a global preset, not on another project preset.

## One script, many episodes

The template sets `args = { episode = "{ep}" }`.
Kazé gives each arg to the script as a variable, like `vspipe --arg episode=01`.
[`main.py`](main.py) reads `episode` and opens `src/<episode>.mkv`.

`script` has no placeholder, so Kazé cannot find the episodes from the file names.
Give the values yourself:

```bash
kaze batch show ep=01..12         # Show S2 - 01 to Show S2 - 12
kaze batch show ep=01..03,07,SP   # ranges and single values can mix
kaze run
```

## In the TUI

Open the TUI in this folder, so it finds `pyproject.toml`:

```bash
cd examples/04-pyproject
kaze
```

- `/batch`, then choose the template `show`.
  In the values field, type `ep=01..12`, as on the command line.
  If you leave it empty, the screen shows an error, because `script` has no placeholder.
- The list shows the jobs before they are added. Uncheck the ones you do not want.
- `/presets` lists `x265-mod` and `opus-show` as project presets, and shows that `opus-show` builds on `opus`.
- `/jobs` shows the progress. The jobs start by themselves.

## Output

```
out/
├── Show S2 - 01.mkv
├── ...
└── Show S2 - 12.mkv
```

# Examples

Each folder is a small project that shows how to set up Kazé.
Read them in order: each one adds a few ideas to the one before.

| Folder                          | What it shows                                                    |
| ------------------------------- | ---------------------------------------------------------------- |
| [01-single-job](01-single-job/) | One script and one job file. No presets.                         |
| [02-movie](02-movie/)           | Global presets, one video and two audio tracks, subtitles        |
| [03-series](03-series/)         | `kaze.toml` with project presets and a job template for a season |
| [04-pyproject](04-pyproject/)   | `pyproject.toml`, a `.venv`, one script with args, a local x265  |
| [config](config/)               | `settings.toml` and the global presets that 02 and 04 use        |

The sources, subtitles and encoder builds are not included.
Put your own files where the folder trees show them, or change the paths.

## The global config

[config](config/) has the same layout as `<config>`, the folder of your settings.
The main README says where it is on your system.

```
config/
├── settings.toml        copy to <config>/settings.toml
└── presets/
    ├── x265-slow.toml   copy to <config>/presets/
    ├── flac.toml
    └── opus.toml
```

The file name of a preset is its name: `presets/x265-slow.toml` is the preset `x265-slow`.

## Where Kazé looks

| What           | Where                                                                                    |
| -------------- | ---------------------------------------------------------------------------------------- |
| Python         | `python` in the job, a `.venv` near the script, the last one used, then `default_python` |
| Encoder binary | `binary` in the track or preset, then `[tools]` in the settings, then PATH               |
| Presets        | the project file (`kaze.toml` or `pyproject.toml`), then `<config>/presets`              |
| Project file   | the folder of the job file (the current folder for templates and the TUI), then parents  |
| Relative paths | the folder of the file that has them: the job file, the preset or the project file       |
| Script paths   | the folder of the script, because Kazé runs the script there                             |

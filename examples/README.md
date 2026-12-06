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
[Settings](https://ichunjo.github.io/kazesynth/configuration/settings/#where-the-settings-live) in the documentation says where it is on your system.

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

The documentation has a table of where Kazé looks for Python, encoders, presets and project files, and where relative paths start: [Where Kazé looks](https://ichunjo.github.io/kazesynth/configuration/where-kaze-looks/).

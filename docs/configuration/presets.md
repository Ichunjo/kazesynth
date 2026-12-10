# Presets

A preset is the encoder part of a track, saved under a name.
It holds the tool, its binary, its options and its extra arguments.
Instead of repeating the same options in every job, a track says `preset = "x265-slow"` and gets them from the preset.

There are two kinds of presets.
**Global presets** live in your config folder and work in every project.
**Project presets** live in a project file and only apply to that project.

## Global presets

Global presets are TOML files in `<config>/presets`, where `<config>` is your [config folder](settings.md#where-the-settings-live).
The file name is the preset name, so `presets/x265-slow.toml` is the preset `x265-slow`.

```toml title="<config>/presets/x265-slow.toml"
tool = "x265"
options = { preset = "slow", crf = 16, aq-mode = 3, psy-rd = 2.0, deblock = "-1:-1", sao = false }
```

| Key          | Type         | Default                | Meaning                                                          |
| ------------ | ------------ | ---------------------- | ---------------------------------------------------------------- |
| `tool`       | text         | required               | The encoder, one of `x264`, `x265`, `flac`, `opusenc` or `qaac`. |
| `binary`     | path or name | `[tools]`, then `PATH` | The encoder executable.                                          |
| `options`    | inline table | none                   | Encoder options. Each one becomes a flag.                        |
| `extra_args` | list of text | none                   | Encoder arguments, passed unchanged after the options.           |

A relative `binary` starts at the presets folder.

The easiest way to make global presets is the Presets screen of the TUI (`/presets`).
It lists every option the tool knows, with a short help for each one,
and a new preset starts with the recommended options of its tool.
Names may use letters, digits, `.`, `_` and `-`.

## Project presets

Project presets are written in the [project file](projects.md), as `[presets.<name>]` tables in a `kaze.toml`,
or as `[tool.kaze.presets.<name>]` tables in a `pyproject.toml`.
They take the same keys as global presets, plus `preset`.

| Key          | Meaning                                                             |
| ------------ | ------------------------------------------------------------------- |
| `preset`     | A preset to build on. Without it, `tool` is required.               |
| `tool`       | The encoder.                                                        |
| `binary`     | The encoder executable. A relative path starts at the project file. |
| `options`    | Encoder options.                                                    |
| `extra_args` | Encoder arguments, passed unchanged after the options.              |

```toml title="kaze.toml"
[presets.x265-show]
tool = "x265"
options = { preset = "slower", crf = 15 }

[presets.x265-slow]
preset = "x265-slow"     # the global preset with the same name
options = { crf = 20 }   # replaces only crf

[presets.x265-grain]
preset = "x265-show"     # the project preset above
options = { aq-mode = 3 }
```

A project preset wins over a global preset with the same name. That is how the second preset above works.
Inside this project, `x265-slow` means the global `x265-slow` with a different `crf`.
The TUI shows this in the Source column of `/presets`, as "project, hides global" or "project, based on x265-slow".

A project preset can also build on another project preset, as `x265-grain` does above.
As for a track, the project preset wins over a global preset with the same name,
unless the base has the name of the preset itself, like `x265-slow`.
When you change a base, the presets built on it change too.

Kazé never writes to the project file, so the TUI can show and copy project presets but not change them.
To change one, you edit the file.

## How a track uses a preset

When a track names a preset, it can still adjust it:

- its `options` replace the preset options with the same name, and leave the others
- its `extra_args` come after the `extra_args` of the preset

The same rules apply when a project preset builds on another preset.

A track that uses a preset cannot also set `tool` or `binary`. If you need another binary, make another preset.

## Presets are copied into the job

When you add a job, Kazé copies the preset into it.
If you change the preset later, jobs that are already queued keep the old options, and only new jobs get the change.
This means a queued job always encodes the way it did when you added it, even if you are already tuning the preset for the next one.

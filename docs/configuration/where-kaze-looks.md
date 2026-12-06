# Where Kazé looks

Kazé tries to find what it needs without asking, such as the Python that runs a script,
the encoders, the presets and the project file.
This page gathers the rules in one place.

| What           | Where Kazé looks, in order                                                                                                                           |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| Python         | `python` in the job, a `.venv` or `venv` next to the script or in a parent, the active `VIRTUAL_ENV`, the last one used there, then `default_python` |
| Encoder binary | `binary` in the track or preset, then `[tools]` in the settings, then `PATH`                                                                         |
| Presets        | the project file, then `<config>/presets`                                                                                                            |
| Project file   | the folder of the job file (the current folder for templates and the TUI), then its parents; `kaze.toml` before `pyproject.toml`                     |
| Relative paths | the folder of the file that has them (the job file, the preset or the project file)                                                                  |
| Script paths   | the folder of the script, because Kazé runs the script there                                                                                         |

## Python

Every time a job starts, Kazé needs an interpreter that has VapourSynth.
If the job sets `python`, that is the one.
Otherwise Kazé looks for a `.venv` or `venv` folder next to the script, then in each parent folder, and then at the active `VIRTUAL_ENV`.
If none exists, it uses the interpreter that last worked for the folder of the script.
Kazé remembers it, so a folder that worked once keeps working.
The last choice is `default_python` from the settings.

If nothing is found, the job fails with a message that says so.

The commands `kaze probe` and `kaze encode` are simpler.
They use `--python`, or a venv near the script, and nothing else.

## Encoders

A `binary` with a folder in it, like `tools/x265.exe`, is a path, read from the folder of the file that has it.
A name without a folder, like `x265-mod`, is looked up in your `PATH`.
Without any `binary`, Kazé uses the path in `[tools]`, or looks for the default name in your `PATH`.

The default names are `x264`, `x265`, `flac`, `opusenc`, `qaac64` and `mkvmerge`.

When you add a job, Kazé warns you about any tool it cannot find.
The job is still added, but its task fails if the tool is still missing when it starts.

## Kazé's own files

Besides your settings, Kazé keeps a few files of its own, in the user folders that platformdirs gives for `kazesynth`.

| Folder     | What is in it                                                                         |
| ---------- | ------------------------------------------------------------------------------------- |
| `<config>` | `settings.toml`, and `presets/` with your global presets                              |
| `<data>`   | `kazesynth.db`, the database of jobs and queues, and the files of the running process |
| `<logs>`   | `daemon.log`, and one `job-<id>` folder per job with one log file per task            |
| `<cache>`  | the worker that Kazé runs with your Python                                            |

With `KAZE_HOME` set, the four folders are `config`, `data`, `logs` and `cache` inside it.

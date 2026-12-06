# A whole season

For a season, writing one job file per episode means writing the same file twelve times with a different number in it.
A job template avoids that.
You describe the job once, with a placeholder such as `{ep}`,
and Kazé makes one job for each value you give it.

Templates live in a project file, next to the presets of the project.

```
03-series/
├── kaze.toml        project presets and the job template
├── common.py        code that every episode uses
├── ep01.py
├── ep02.py
├── ep03.py
├── src/             ep01.mkv, ep02.mkv, ...
└── subs/            ep01.ass, ep02.ass, ...
```

## The project file

A project file is a `kaze.toml` at the root of your project.
Kazé finds it from the folder you work in, or from any subfolder, because it also looks in the parent folders.
It has two kinds of tables, `[presets.<name>]` for presets of this project only and `[jobs.<name>]` for job templates.

```toml title="kaze.toml"
[presets.x265-show]
tool = "x265"
options = { preset = "slower", crf = 15, aq-mode = 3, deblock = "-1:-1", sao = false }

[presets.flac-show]
tool = "flac"
options = { compression-level = 8 }

[jobs.show]
name = "Show - {ep}"
script = "ep{ep}.py"
queue = "show"

[[jobs.show.track]]
node = "last"
preset = "x265-show"
language = "jpn"

[[jobs.show.track]]
node = "last"
preset = "flac-show"
language = "jpn"

[jobs.show.mux]
output = "out/Show - {ep}.mkv"
title = "Show - Episode {ep}"
keep_intermediates = false

[[jobs.show.mux.input]]
path = "subs/ep{ep}.ass"
language = "eng"
default = true
```

A template is a job file inside a table, with placeholders in its strings.
Every `{ep}` is replaced by the value of `ep` for each job.
A template can also say which `queue` its jobs go to, which a job file cannot.

The tracks use `node = "last"`, the last output of the kind the encoder needs.
This helps when one episode needs something special.
Here `ep03.py` keeps the source as output 0 to compare it in a previewer, and puts the filtered clip on output 1.
The same template still encodes the right clip for every episode.

Kazé never writes to the project file. To change a project preset or a template, you edit the file.

## Adding the jobs

When you open the TUI in the project folder,
`/presets` lists `x265-show` and `flac-show` as project presets, and `/batch` shows the template.

The Batch screen asks for the template and its values, such as `ep=01..12` for twelve episodes.
Ranges and single values can mix, as in `ep=01..03,07,SP`, and a range keeps the zero padding of its start,
so `01..12` gives `01`, `02`, … `12`.
The list below shows each job that would be added, with its script and output, and you can untick the ones you want to skip.
The queue starts with the `queue` of the template.

When you leave the values empty, Kazé finds them from the files that match `script`.
Here `ep{ep}.py` matches `ep01.py`, `ep02.py` and `ep03.py`, so you get three jobs, in natural order (`2` comes before `10`).
A placeholder matches any text, so the pattern should only match episode scripts.
`ep{ep}.py` works, but `{ep}.py` would also match `common.py`.

Like presets, the values are copied into each job when you add it.
Editing `kaze.toml` later does not change the jobs that are already queued.

### From the command line

`kaze batch` takes the template name and the same values.
It adds the jobs to the queue, and `kaze run` then runs them.

```bash
kaze batch show ep=01..12         # 12 jobs, from Show - 01 to Show - 12
kaze batch show ep=01..03,07,SP   # ranges and single values can mix
kaze batch show                   # find the episodes from the scripts
kaze run                          # run the queue
```

## One script for every episode

Some projects use a single script for all the episodes, and pass the episode to it as an argument.
Kazé supports this through `args`, which the script receives as variables, like `vspipe --arg episode=01`.

```toml title="pyproject.toml"
[tool.kaze.jobs.show]
name = "Show S2 - {ep}"
script = "main.py"
args = { episode = "{ep}" }
```

```python title="main.py"
episode: str = globals().get("episode", "01")  # the default is for a preview without Kazé
```

Since `script` has no placeholder here, Kazé cannot find the episodes from file names,
so you always give the values, in `/batch` or with `kaze batch show ep=01..12`.

This example also shows that a project file can be a `pyproject.toml`.
If your folder is already a Python project, the same tables go under `[tool.kaze]`, and you keep everything in one file.
A `.venv` in that project is found automatically, so you do not need `default_python`.

## Next

The two examples are [examples/03-series](https://github.com/Ichunjo/kazesynth/tree/master/examples/03-series) (with `kaze.toml`)
and [examples/04-pyproject](https://github.com/Ichunjo/kazesynth/tree/master/examples/04-pyproject) (with `pyproject.toml` and a local x265 build).
Every rule of templates is in [Projects and templates](../configuration/projects.md).

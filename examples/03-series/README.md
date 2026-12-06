# 03 – A series with `kaze.toml`

A show with one script for each episode.
One job template in `kaze.toml` makes the job of every episode, so you write no job files.

```
03-series/
├── kaze.toml        project presets and the job template
├── common.py        code that every episode uses
├── ep01.py
├── ep02.py
├── ep03.py          has one more filter, and the source as output 0
├── src/             your sources: ep01.mkv, ep02.mkv, ... (not included)
└── subs/            your subtitles: ep01.ass, ep02.ass, ... (not included)
```

This example needs no global presets.

## The project file

Kazé looks for a `kaze.toml` in the folder of the job file, then in its parent folders.
The TUI and the commands look from the folder you run them in.
So run them from this folder or from a subfolder.

[`kaze.toml`](kaze.toml) has two parts:

- `[presets.<name>]`: presets for this project only. A track uses them like global presets.
- `[jobs.<name>]`: job templates. A template is a job file with `{placeholders}` in its strings.

## Add the jobs

```bash
cd examples/03-series
kaze batch show ep=01..03   # Show - 01, Show - 02, Show - 03
kaze batch show ep=02       # only episode 02
kaze batch show             # find ep from the files that match ep{ep}.py
kaze run                    # run the queue
```

`ep=01..03` keeps the zero padding of `01`.
Without values, Kazé reads them from the file names that match `script`: `ep01.py` gives `ep=01`.
`common.py` does not match `ep{ep}.py`, so it does not become a job.

Kazé copies the template values into each job when you add it.
If you change `kaze.toml` later, the queued jobs do not change.

## In the TUI

Open the TUI in this folder:

```bash
cd examples/03-series
kaze
```

- `/presets` lists `x265-show` and `flac-show` as project presets.
- `/batch` shows the jobs of `show` before it adds them. You can skip some of them.
  Leave the values field empty to find the episodes from the scripts, or type `ep=01..03`.
  The queue field starts with `show`, the queue of the template.
- `/jobs` shows the progress. The jobs start by themselves.

## Output

```
out/
├── Show - 01.mkv
├── Show - 02.mkv
└── Show - 03.mkv
```

## Next

[04-pyproject](../04-pyproject) keeps the same setup in a Python project, with one script for every episode.

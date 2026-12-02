# 01 – One job file

The smallest setup: one script and one job file.
It needs no presets and no settings.

```
01-single-job/
├── ep01.mkv     your source (not included)
├── ep01.vpy     the VapourSynth script
└── ep01.toml    the job file
```

## The script

[`ep01.vpy`](ep01.vpy) has two outputs.
Output 0 is the video and output 1 is the audio.

## The job file

[`ep01.toml`](ep01.toml) has one `[[track]]` for each output.
`node` is the output index of the script.
`tool` is the encoder, and `options` are its flags.

`[mux]` puts the tracks into one MKV file with mkvmerge.

## Run it

```bash
cd examples/01-single-job
kaze run ep01.toml
```

Kazé adds the job and runs it in this terminal.
The script needs a Python with VapourSynth.
There is no venv in this folder, so Kazé uses `default_python` from the settings (see [config](../config)).

When it is done, the folder has these new files:

```
ep01_0.hevc      the video track (<job file name>_<node>.<ext>)
ep01_1.flac      the audio track
Show - 01.mkv    the final file
```

The track files stay after the mux.
Add `keep_intermediates = false` to `[mux]` to delete them.

## In the TUI

```bash
cd examples/01-single-job
kaze
```

- `/import`, then type `ep01.toml`. A relative path starts at the folder where you opened the TUI.
  The job goes to the default queue.
- Or `/new`, to make the same job step by step from `ep01.vpy`.
  At the end, "Save as job file…" writes a job file like `ep01.toml`.

The TUI starts the process that runs jobs, so the job starts by itself.
`/jobs` shows its progress.
If you quit while it runs, the TUI asks if the job keeps running in the background.

## Next

- `kaze template ep02.toml` writes a job file that lists every field in comments.
- [02-movie](../02-movie) uses presets, so you do not repeat encoder options in each job.

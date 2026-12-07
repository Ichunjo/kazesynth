# Getting started

This page walks you through a first encode,
from an empty folder to a finished MKV file.

## What you need

Kazé itself runs on Python 3.15, in the tool environment that `uv tool install` creates.
You never have to install it next to VapourSynth.

Your scripts run in **your** Python, the one where VapourSynth is installed.
It must be Python 3.12 or newer. To read a script, Kazé starts a small worker with that Python, so it never imports VapourSynth itself.
[How it works](how-it-works.md) explains this in more detail.

Kazé also needs the programs that do the actual work:

- the encoders you plan to use: `x264`, `x265`, `flac`, `opusenc` or `qaac64`;
- `mkvmerge`, from MKVToolNix, if you want Kazé to mux the tracks into an MKV file.

[Getting the programs](encoders.md#getting-the-programs) tells you where to download each of them.

Kazé looks for them in your `PATH`.
If a program lives somewhere else, you can give its path in the [settings](configuration/settings.md),
either in the file or in the Settings screen of the TUI.
That screen also shows whether Kazé can find each tool.

!!! tip "Checking your Python"

    `kaze env` takes the path of an interpreter and tells you which Python and VapourSynth versions it has.
    It is a quick way to check that Kazé can use it.

    ```bash
    kaze env C:/Python/Python313/python.exe
    ```

## Which Python runs your script

Kazé tries to find the right Python by itself.
If your script has a `.venv` or `venv` folder next to it, or in a parent folder, Kazé uses that one.
Otherwise it uses the last Python that worked for the same folder,
and as a last resort the `default_python` of your settings.

If you do not use virtual environments, the simplest choice is to set `default_python` once.
You can do it in the Settings screen of the TUI (`/settings`), or in `settings.toml`.

```toml
default_python = "C:/Python/Python313/python.exe"
```

## A first job

Say you have an episode, `ep01.mkv`, and a script `ep01.vpy` that sets two outputs:

- the filtered video as output 0
- the audio as output 1

```python
import vapoursynth as vs

core = vs.core

clip = core.bs.VideoSource("ep01.mkv")
clip = core.resize.Bicubic(clip, format=vs.YUV420P10)
clip.set_output(0)

audio = core.bs.AudioSource("ep01.mkv")
audio.set_output(1)
```

## Building the job in the TUI

The TUI is the easiest place to start. You open it in the folder of your script.

```bash
kaze
```

The `/` key shows the commands, and `/new` is the one that builds a job.
It asks for the script first, then checks the Python that will run it and shows its Python and VapourSynth versions.

Next, Kazé loads the script and lists its outputs.
It selects the audio outputs and the first video output for you, with x265 for video and flac for audio,
and you can change the encoder or the language of each output there.
The last step asks for the job name, the name of the MKV file and the queue.

**Add job** puts the job in the queue.
The TUI starts the background process by itself, so the job starts right away, and `/jobs` shows its progress.
The audio is encoded first, then the video, then the mux.
When the job is done, the folder holds the MKV file,
and the two encoded tracks are in a `raw` folder next to it.

```
Show - 01.mkv        the final file
raw/ep01_0.hevc      the video track (<job name>_<output>.<ext>)
raw/ep01_1.flac      the audio track
```

The track files stay after the mux, which is handy if you want to check them
or [patch a few frames](fixing.md#patch-frames-of-a-finished-encode) later.
If you would rather have them deleted, you can untick "Keep the encoded tracks after muxing" in the last step.
Kazé then also removes the `raw` folder when it is empty.

You can close the TUI while the job runs. Kazé asks whether to keep the job running in the background,
and the encode goes on without the TUI.

## The same job as a file

Every job can also be written as a short TOML file, a job file.
The last step of `/new` has a **Save as job file…** button that writes it for you, and you can also write one by hand.
This one describes the same job.

```toml title="ep01.toml"
script = "ep01.vpy"

[[track]]
node = 0
tool = "x265"
options = { preset = "slow", crf = 16 } # gives --preset slow --crf 16
language = "jpn"

[[track]]
node = 1
tool = "flac"
language = "jpn"

[mux]
output = "Show - 01.mkv"
```

Each `[[track]]` encodes one output, which you pick with `node`, the same index as in `set_output()`.
The `[mux]` table then puts the encoded tracks into one MKV file.
If you want the track files deleted after the mux, you can add `keep_intermediates = false` to it.

Job files are useful when you want to keep a job, edit it in a text editor, or reuse it later.
`kaze template ep01.toml` writes a job file where every field is listed and explained in comments,
so you only remove the `#` in front of the lines you need.

In the TUI, `/import` adds a job file to a queue.
From the command line, `kaze run ep01.toml` adds it and runs it right in your terminal, with the progress of each task.
A plain `kaze run` keeps your terminal busy until the queue is empty,
while `kaze run --background` runs the jobs in a background process, as the TUI does.
[Queues and the background process](queues.md) explains the difference.

## Next steps

This example is also in the repository, as [examples/01-single-job](https://github.com/Ichunjo/kazesynth/tree/master/examples/01-single-job).
From here, [What are you encoding?](encoding/index.md) shows how the setup grows when your project does:

- presets for options you reuse
- subtitles and chapters for a movie
- job templates for a whole season

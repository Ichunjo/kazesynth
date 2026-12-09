# How it works

You do not need this page to use Kazé.
It explains what happens behind the scenes, which helps when something does not behave as you expect.

## Two Pythons

Kazé runs on Python 3.15, in the tool environment that `uv tool install` creates.
Your scripts run on your own Python, the one where VapourSynth and your plugins are installed,
which can be any version from 3.12 on.

Kazé never imports VapourSynth itself.
To read or render a script, it starts a small worker with your Python.
The worker ships inside Kazé, and Kazé copies it into its cache folder
as a single file that it runs directly.
Nothing is installed into your Python, and none of Kazé's own packages end up on its path.

The worker loads your script, describes its outputs, and sends the frames of one output to the encoder.
When Kazé checks an interpreter, in the New job screen or with `kaze env`,
it is this worker that answers with the Python and VapourSynth versions.

## How a script runs

Kazé runs a script the way `vspipe` does.

The current folder is the folder of the script, and that folder is on the import path,
so a script can open its source with a relative path and import a shared module that lives next to it,
like the `common.py` of the [season example](encoding/season.md).

Script arguments, from `args` in a job file, become variables of the script, like `vspipe --arg`.
A script can read one with `globals().get("episode", "01")`, which also keeps a default for previewing the script without Kazé.

## One process runs the jobs

The jobs run in a single process, which is either a background process that the TUI
or `kaze run --background` starts, or `kaze run` in a terminal.
The TUI and the other commands are clients. They read the job list from Kazé's database,
and they ask the running process to add, cancel or pause jobs.

This has a few useful effects:

- you can close the TUI, or the terminal, without stopping an encode.
- the TUI and the CLI always agree on the state of every job.
- jobs from several terminals share the same queues and limits.

[Queues and the background process](queues.md) describes how this process starts and stops.

## What happens during a job

A job is a list of tasks, one for each track and one for the mux.
The audio tasks run first, then the video, then the mux.

For each encode task, Kazé starts the worker with your Python and the encoder side by side, and connects them with a pipe.
The worker writes the frames, the encoder reads them,
and Kazé follows the progress in the output of the encoder.
Everything the worker and the encoder print goes to the log of the task,
which you can read in the job details of the TUI, or print with `kaze log`.

When every track is encoded, the mux task calls mkvmerge with the track files and the other inputs.
mkvmerge writes to a temporary file that ends in `.muxing`, and Kazé gives it the name of the MKV only when mkvmerge succeeds.
So the output folder never holds a half-written MKV, even when a mux fails or you stop it.
If the job asks for it, Kazé then deletes the track files, and their folder when it is empty.

Because each task is recorded in the database as it finishes, an interrupted job never has to start from nothing.
A retry skips the tasks that are done, and continue even keeps the part of the video that was already encoded.
See [Fixing an encode](fixing.md).

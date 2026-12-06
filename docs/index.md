# Kazé

<div align="center" markdown>
![The Kazé TUI](https://raw.githubusercontent.com/Ichunjo/kazesynth/refs/heads/master/assets/home.svg){ width="700" }
</div>

Kazé is a lightweight terminal UI and command line tool for queuing
and managing VapourSynth encode jobs.

You describe a job once, with the script to run, the outputs to encode, the encoder for each one,
and how to mux the result into an MKV file.
Kazé then takes care of the rest.
It pipes the frames of your script to x264, x265, flac, opusenc or qaac,
keeps track of the progress, and calls mkvmerge at the end.

The jobs wait in queues and run in a background process.
This means you can close the terminal, come back later, and find your encodes still running.

## Installation

Kazé is installed as its own tool with [uv](https://docs.astral.sh/uv/), so it does not need to live next to VapourSynth.

```bash
uv tool install --python 3.15 kazesynth
```

Your scripts still run with your own Python and your own VapourSynth.
[Getting started](getting-started.md) explains what Kazé expects to find on your system.

## A first look

`kaze` opens the TUI. From there, `/new` builds a job step by step.
It loads your script, lists its outputs, and lets you pick an encoder for each of them.
`/jobs` then follows the progress of every job.

```bash
kaze
```

A job can also be written as a short TOML file, which the TUI can save for you.
This one encodes the video of `ep01.vpy` with x265, the audio with flac, and puts both tracks into an MKV file.

```toml
script = "ep01.vpy"

[[track]]
node = 0
tool = "x265"
options = { preset = "slow", crf = 16 }

[[track]]
node = 1
tool = "flac"

[mux]
output = "Episode 01.mkv"
```

`/import` in the TUI adds such a file to a queue.
If you prefer the command line, `kaze run ep01.toml` adds the job and runs it in your terminal.

## Where to go next

- [Getting started](getting-started.md) walks you through a first encode.
- [What are you encoding?](encoding/index.md) helps you find the setup that fits your project, from a single episode to a whole season.
- [The TUI](tui.md) and [The CLI](cli.md) describe every screen and every command.
- The [Configuration](configuration/job-files.md) pages list every field of the files that Kazé reads.

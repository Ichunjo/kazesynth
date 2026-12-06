# Kazé

<div align="center">
  <img src="https://raw.githubusercontent.com/Ichunjo/kazesynth/refs/heads/master/assets/home.svg" height="500"/>

A lightweight terminal UI for queuing and managing VapourSynth encode jobs.

**[Documentation](https://ichunjo.github.io/kazesynth/)**
</div>

Kazé runs your VapourSynth scripts through x264, x265, flac, opusenc or qaac, and muxes
the result with mkvmerge. The jobs wait in queues and run in a background process, so
your encodes keep going after you close the terminal. You can manage them from the TUI
or from the command line.

## Installation

```bash
uv tool install --python 3.15 kazesynth
```

Kazé lives in its own tool environment. Your scripts still run with your own Python
(3.12 or newer) and your own VapourSynth.

## A first look

`kaze` opens the TUI, where `/new` builds a job step by step from your script and
`/jobs` follows its progress.

A job can also be written as a short TOML file:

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

`/import` in the TUI adds it to a queue, and `kaze run ep01.toml` adds it and runs it in
your terminal.

The [documentation](https://ichunjo.github.io/kazesynth/) covers the TUI, the CLI,
every configuration file, and guides for an episode, a movie and a whole season. The
[examples](https://github.com/Ichunjo/kazesynth/tree/master/examples) folder has small
projects that you can run as they are.

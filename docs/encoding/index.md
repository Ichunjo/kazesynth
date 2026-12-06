# What are you encoding?

Kazé has a few building blocks, and you rarely need all of them at once.
A single episode only needs a job file.
A season is easier with a project file that holds presets and one job template for all the episodes.

This section starts from what you are encoding and shows the setup that fits it.

| You are encoding…    | What you need                                            | Read                        | Example                                 |
| -------------------- | -------------------------------------------------------- | --------------------------- | --------------------------------------- |
| One episode, a short | One job file                                             | [One episode](episode.md)   | [01-single-job][ex01]                   |
| A movie              | One job file, global presets, subtitles, chapters, fonts | [A movie](movie.md)         | [02-movie][ex02]                        |
| A whole season       | A project file with project presets and a job template   | [A whole season](season.md) | [03-series][ex03], [04-pyproject][ex04] |

## How the pieces fit together

A **job file** describes one job, with the script, one `[[track]]` for each output to encode, and the mux.
It is the base of everything else.

A **preset** is the encoder part of a track, saved under a name.
Instead of writing the same x265 options in every job, a track can say `preset = "x265-slow"`.
Global presets live in your config folder and work for every project.
See [Presets](../configuration/presets.md).

A **project file** is a `kaze.toml`, or a `[tool.kaze]` table in a `pyproject.toml`.
It holds presets for one project, and **job templates**,
which are job files with placeholders like `{ep}`, so that one template makes the jobs of every episode.
See [Projects and templates](../configuration/projects.md).

Each guide adds a few of these ideas to the one before,
so reading them in order is the easiest way to learn them.

[ex01]: https://github.com/Ichunjo/kazesynth/tree/master/examples/01-single-job
[ex02]: https://github.com/Ichunjo/kazesynth/tree/master/examples/02-movie
[ex03]: https://github.com/Ichunjo/kazesynth/tree/master/examples/03-series
[ex04]: https://github.com/Ichunjo/kazesynth/tree/master/examples/04-pyproject

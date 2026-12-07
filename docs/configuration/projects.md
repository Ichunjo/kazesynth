# Projects and templates

A project file holds what belongs to one project, that is its own [presets](presets.md)
and job templates that make the jobs of a whole season from one description.

## The project file

The project file is a `kaze.toml`.
If your folder is already a Python project, you can use the `pyproject.toml` instead, and write the same tables under `[tool.kaze]`.

=== "kaze.toml"

    ```toml
    [presets.x265-show]
    tool = "x265"
    options = { preset = "slower", crf = 15 }

    [jobs.show]
    script = "ep{ep}.vpy"
    ```

=== "pyproject.toml"

    ```toml
    [tool.kaze.presets.x265-show]
    tool = "x265"
    options = { preset = "slower", crf = 15 }

    [tool.kaze.jobs.show]
    script = "ep{ep}.vpy"
    ```

The file has only two kinds of tables, `presets` and `jobs`.
Relative paths in it start at the folder of the file.

Kazé finds the project file by looking in a folder, then in each of its parents.
For a job file, the search starts in the folder of the job file.
For the TUI and for `kaze batch`, it starts in the folder you run them in.
If one folder has both files, `kaze.toml` wins, and a `pyproject.toml` without a `[tool.kaze]` table does not count.

`kaze template kaze.toml` writes a project file that lists every field in comments.

Kazé only reads the project file and never writes to it.
To change a project preset or a template, you edit the file.
The TUI reads it again when you open `/batch` or come back to `/presets`, so you can edit it while the TUI is open.

## Job templates

A job template is a job file inside a `[jobs.<name>]` table, with placeholders like `{ep}` in its strings.
Kazé makes one job for each set of values you give it.

=== "kaze.toml"

    ```toml
    [jobs.show]
    name = "Show - {ep}"
    script = "ep{ep}.vpy"
    queue = "night"

    [[jobs.show.track]]
    node = "last"
    preset = "x265-show"

    [[jobs.show.track]]
    node = "last"
    tool = "flac"

    [jobs.show.mux]
    output = "out/Show - {ep}.mkv"
    ```

=== "pyproject.toml"

    ```toml
    [tool.kaze.jobs.show]
    name = "Show - {ep}"
    script = "ep{ep}.vpy"
    queue = "night"

    [[tool.kaze.jobs.show.track]]
    node = "last"
    preset = "x265-show"

    [[tool.kaze.jobs.show.track]]
    node = "last"
    tool = "flac"

    [tool.kaze.jobs.show.mux]
    output = "out/Show - {ep}.mkv"
    ```

A template takes every key of a [job file](job-files.md), with the same meaning, plus one more.

| Key     | Default           | Meaning                                                          |
| ------- | ----------------- | ---------------------------------------------------------------- |
| `queue` | the default queue | The queue for the jobs of this template. `--queue` wins over it. |

Placeholders work in every string of the template, also inside lists and tables, but not in keys, numbers or booleans.
`{{` and `}}` give literal braces.

Without `name`, each job is named after the template and its values, like `show_01`,
and so are the default track files.
As in a job file, they go into a `raw` folder next to the MKV when the template has a mux.

### Giving values

You give the values as `key=values`, either in the Values field of `/batch` in the TUI,
which shows the jobs before it adds them, or after the template name with `kaze batch` on the command line.

```bash
kaze batch show ep=01..12         # 12 jobs
kaze batch show ep=01..03,07,SP   # ranges and single values can mix
kaze batch show ep=01..12 ver=v2  # a key with one value goes to every job
```

Values are separated by commas, and `a..b` is a range of whole numbers.
A range keeps the zero padding of its start, so `01..12` gives `01`, `02`, … `12`.

When a template has several placeholders, only one key can have several values, and Kazé makes one job for each of them.
The other keys have a single value, which every job gets, like `ver=v2` above.

Every placeholder needs values, and every key must be a placeholder of the template.
A key that does not match, often a typo, is an error rather than being silently ignored.

### Finding the values from files

When you give no values, Kazé finds them from the files that match `script`.
With `script = "ep{ep}.vpy"`, the files `ep01.vpy`, `ep02.vpy` and `ep10.vpy`
give `ep=01`, `ep=02` and `ep=10`, in natural order, so `2` comes before `10`.

A placeholder matches any text within one file or folder name, so the pattern should only match episode scripts.
`ep{ep}.vpy` or `{ep}/main.vpy` work well. `{ep}.vpy` would also match a `common.vpy` next to the episodes.

Only placeholders that appear in `script` can be found this way.
If the episode reaches the script through `args` instead, as in `args = { episode = "{ep}" }`, you always give the values yourself.

### Values are copied into the jobs

Like presets, the values of a template are copied into each job when you add it.

Editing the project file later does not change the jobs that are already queued.
This is one more reason to look at the list in `/batch` before you add the jobs.
There you can check their names and outputs, and skip the ones you do not want.

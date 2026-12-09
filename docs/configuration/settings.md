# Settings

The settings live in `settings.toml`, in your config folder.
Every key is optional, and a missing file simply means the defaults.
The Settings screen of the TUI (`/settings`) edits it for you, and you can also edit the file by hand.

!!! info
    When you edit the file by hand, it notices the change within a few seconds.

## Where the settings live

`<config>` is the user config folder that [platformdirs](https://platformdirs.readthedocs.io) gives for `kazesynth`.

=== "Windows"

    ```
    %LOCALAPPDATA%\kazesynth
    ```

=== "macOS"

    ```
    ~/Library/Application Support/kazesynth
    ```

=== "Linux"

    ```
    $XDG_CONFIG_HOME/kazesynth, or ~/.config/kazesynth
    ```

The folder holds `settings.toml` and the `presets` folder of your [global presets](presets.md#global-presets).
The title of the Settings screen shows the full path of the file.

If you would rather keep all of Kazé's files in one place, you can set the `KAZE_HOME` environment variable.
Kazé then uses `$KAZE_HOME/config` as `<config>`, and keeps its data, cache and logs next to it.

## Keys

| Key                 | Default             | Meaning                                                                 |
| ------------------- | ------------------- | ----------------------------------------------------------------------- |
| `theme`             | `catppuccin-frappe` | The Textual theme of the TUI.                                           |
| `default_python`    | none                | The interpreter for scripts where Kazé finds no other.                  |
| `on_failure`        | `"stop"`            | What new queues do after a failed job, `"stop"` or `"continue"`.        |
| `on_done`           | `"running"`         | The state of new queues after the last job, `"paused"` or `"running"`.  |
| `max_parallel_jobs` | `0`                 | The most jobs that run at the same time over all queues. 0 is no limit. |
| `keep_awake`        | `true`              | Keep the computer awake while jobs run.                                 |
| `tools`             | none                | The `[tools]` table, with the executable of each tool.                  |

```toml title="settings.toml"
theme = "catppuccin-frappe"
default_python = "C:/Python/Python313/python.exe"
on_failure = "stop"
on_done = "running"
max_parallel_jobs = 1

[tools]
mkvmerge = "C:/Program Files/MKVToolNix/mkvmerge.exe"
qaac = "D:/tools/qaac64.exe"
```

`default_python` is the last choice when Kazé looks for the interpreter of a job.
A venv near the script, or the interpreter that last worked for its folder, comes first.
If you work without virtual environments, this is the one key you will want to set.

`on_failure` and `on_done` only apply to queues created after you change them.
Each existing queue keeps its own values, which you change in the Queues screen or with `kaze queue NAME`.
[Queues](../queues.md) explains the choices.

`keep_awake` stops the computer from going to sleep after a time without use while a job runs.
The screen can still turn off.
[Overnight encodes](../queues.md#overnight-encodes) explains what it does and what it cannot prevent.

## Tools

The `[tools]` table tells Kazé where to find a program that is not in your `PATH`.
The keys are `x264`, `x265`, `flac`, `opusenc`, `qaac` and `mkvmerge`.
Note that the key for qaac is `qaac`, even though the program it looks for by default is `qaac64`.

Without an entry,
Kazé looks for the program in your `PATH`.
A track or a preset can also set its own `binary`,
which wins over `[tools]`.
The Settings screen shows each tool,
the path Kazé will use,
and whether it can find it.

!!! note "Saving from the TUI removes comments"

    When you save settings in the TUI, Kazé rewrites `settings.toml` from scratch, so any comments in it are lost.

    The TUI asks before it does this.

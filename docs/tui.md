# The TUI

`kaze` with no arguments opens the TUI.
It is the easiest way to build jobs, follow their progress, and manage queues, presets and settings.

```bash
kaze
```

The TUI does not run the jobs itself.
It connects to the background process that runs them, so your encodes keep going when you close the TUI.
[Queues and the background process](queues.md) explains how this works.

The folder you open the TUI in matters.
Kazé looks for a [project file](configuration/projects.md) there, or in a parent folder,
and uses its presets and job templates.

## Finding your way

The main menu shows a short summary of your jobs, such as "2 running · 1 pending", and the list of commands.
You can run a command from that list with ++enter++, or press `/` anywhere to open the command palette and type its name.

| Command     | What it does                                  |
| ----------- | --------------------------------------------- |
| `/jobs`     | Jobs and their progress                       |
| `/new`      | New job from a script                         |
| `/import`   | Add a job file (TOML)                         |
| `/batch`    | Add jobs from a project job template          |
| `/queues`   | Manage queues behavior                        |
| `/presets`  | Encoder presets                               |
| `/settings` | Settings                                      |
| `/shutdown` | Shut down the computer when all jobs are done |
| `/quit`     | Quit Kazé                                     |

++escape++ takes you back from any screen.
The footer at the bottom shows the keys that make sense right now.
Some keys are not shown in the footer to keep it short.
`?` opens the key help, which lists every key of the current screen.

!!! tip "Using the mouse"

    The TUI also works with the mouse.
    You can click a command, a row or a button, and scroll lists and logs with the wheel.

## Jobs

`/jobs` lists every job with its queue, state, current task and progress.

While a job encodes, the progress column shows the percentage, the frame count, the speed, the bitrate and the time left.
When a job has failed, it shows the start of the reason instead.
The list also picks up changes made outside the TUI, for example by `kaze add` in another terminal.

| Key                           | Action                                                       |
| ----------------------------- | ------------------------------------------------------------ |
| ++enter++                     | Open the details of the job                                  |
| `n`                           | Make a new job                                               |
| `p`                           | Pause or resume the running encode                           |
| `c`                           | Cancel the job                                               |
| `r`                           | Retry a failed or cancelled job                              |
| `R`                           | Continue a stopped encode, keeping the video already encoded |
| `P`                           | Patch frames of a finished encode                            |
| `e`                           | Edit the job                                                 |
| `s`                           | Save the job as a job file                                   |
| `x`                           | Remove the job and its logs                                  |
| `X`                           | Remove all done jobs and their logs                          |
| ++shift+up++ / ++shift+down++ | Move the job up or down in its queue                         |

Editing and removing only work on jobs that are not active, so you cancel a job first.
When you save an edited job, all its tasks run again.
Removing a job deletes its logs but keeps the files it encoded.

Retry, continue and patch are described in [Fixing an encode](fixing.md).
For a patch, the TUI asks for the frames to encode again, like `1200-1450 30000-30200`.

## Job details and logs

++enter++ on a job opens its details, with the script, the Python that runs it, and the list of its tasks.

A job has one task for each track, plus one for the mux.
Below the tasks, a panel shows the log of the selected task,
so moving through the tasks with the arrow keys switches between their logs.
The log follows new output as long as you stay at the bottom.
From the command line, [`kaze log`](cli.md#kaze-log) prints the same logs.

When a job waits in a paused queue, the log panel tells you so,
since that is the most common reason for a job that does not start.

The same keys as in the job list work here: `p`, `c`, `r`, `R` and `P`.

## New job

`/new`, or `n` in the job list, builds a job from a script in four steps.
++escape++ always goes back one step.

1. **Script.**

    The path of your `.vpy` or `.py` script, with completion.
    The right arrow accepts the suggested path.
    You can also give script arguments, one `name=value` per line, like `vspipe --arg`.

2. **Python interpreter.**

    Kazé lists the interpreters it can find for this script and checks each one in the background,
    showing its Python and VapourSynth versions.
    [Where Kazé looks](configuration/where-kaze-looks.md#python) gives the order it tries them in.
    If none fits, you can type the path of another one.

3. **Outputs.**

    Kazé loads the script, which can take a moment when the source has to be indexed,
    and lists its outputs with their format, size, frame rate and length.
    All audio outputs and the first usable video output are selected.
    `Space` selects or skips an output, `e` changes its encoder (a preset, or a tool with its recommended options), and `l` sets its language.

4. **Output.**

    The job name, the output folder, and the mux.
    The mux settings are the name of the MKV file, the folder of the encoded tracks, whether to keep them,
    a chapter file, attachments, other mkvmerge options, and other files to mux as they are, such as subtitles.
    The encoded tracks go into a `raw` folder in the output folder, so the output folder only holds the MKV files.
    You can type another folder, and a relative one starts at the output folder, so `.` puts the tracks next to the MKV.
    Without a mux, the encoded tracks are the result, so they go into the output folder itself.
    You can add one with the **Add file…** button, or with `a` when the focus is not in a text field.
    Then you pick the queue.

**Add job** puts the job in the queue.
Before that, Kazé warns you if a tool cannot be found, or if an output file already exists and would be overwritten.

**Save as job file…** writes the job as a TOML file instead, which you can keep, edit, or add later with `/import` or `kaze add`.

## Import

`/import` adds an existing job file.
It asks for the file, then for the queue, and does the same as `kaze add FILE --queue NAME`.
The job file uses the presets of its own project, the one found from the folder of the file.

## Batch

`/batch` adds the jobs of a [job template](configuration/projects.md#job-templates) from the project of the current folder.

You pick the template and type the values, as with `kaze batch` on the command line, for example `ep=01..12`.
If you leave the values empty, Kazé finds them from the files that match the `script` of the template.

The list below updates as you type, and shows each job with its script and output.
All jobs are ticked at first, and ++space++ skips the ones you do not want.

**Add jobs** adds the rest to the chosen queue, which starts with the `queue` of the template.

## Queues

`/queues` shows each queue, whether it is paused, how many jobs it runs in parallel,
what it does after a failure and after its last job, and its progress.

| Key       | Action                                                |
| --------- | ----------------------------------------------------- |
| `n`       | Make a new queue                                      |
| `p`       | Pause or resume the queue                             |
| `+` / `-` | Run more or fewer jobs of this queue at the same time |
| `f`       | Switch what the queue does after a failure            |
| `d`       | Switch the state of the queue after its last job      |
| `x`       | Delete the queue (it must have no jobs)               |

On failure, a queue can **stop**, which pauses it so you can look at the problem, or **continue** with the next job.
On done, once its last job has ended, a queue can become **paused**, so the jobs you add later wait for you,
or stay **running**.

See [Queues](queues.md) for how this plays out.

## Presets

`/presets` lists your presets with their tool and arguments.

The Source column tells you where each one comes from:

- a global preset from your config folder
- a project preset
- a project preset that hides a global one with the same name
- a project preset based on another preset

| Key            | Action            |
| -------------- | ----------------- |
| `n`            | Make a new preset |
| `e`, ++enter++ | Edit the preset   |
| `c`            | Copy the preset   |
| `x`            | Delete the preset |

The editor lists every known option of the tool.

++enter++ changes an option. A yes/no option flips, an option with choices opens a list, and the others ask for a value.

The help line under the table explains the selected option.
++delete++ unsets an option, so the tool uses its own default.
Extra arguments go in the field below, and ++ctrl+s++ saves.
When you change the tool, the options start again from the recommended options of the new tool.

Project presets come from your project file, which Kazé never writes to.
You can view and copy them here, for example to turn one into a global preset,
but changing or deleting one means editing the file.

## Settings

`/settings` edits [settings.toml](configuration/settings.md):

- the theme
- the default Python
- what new queues do on failure
- the maximum number of jobs that run at the same time over all queues
- whether Kazé keeps the computer awake while jobs run

The table of tools shows, for each encoder and for mkvmerge, the path Kazé uses and whether it can find it.
++enter++ sets a path, and ++delete++ removes it, so that Kazé looks in your `PATH` again.
The status updates as soon as you change a path, so you can check a fix before you save it with ++ctrl+s++.

## Quitting

`q` on the main menu,
or ++ctrl+q++ anywhere,
quits the TUI.
If jobs are running,
Kazé asks what to do with them:

- **Keep running in background** closes the TUI and leaves the jobs running.
    You can open the TUI again later,
    or follow them with `kaze jobs` and `kaze log`.

- **Keep running, then shut down** does the same,
    and shuts the computer down once the jobs are done, as `/shutdown` does.
    [Overnight encodes](queues.md#overnight-encodes) explains when this happens and how to cancel it.

- **Stop jobs and quit** stops the background process.
    Its running jobs are cancelled,
    and you can [continue](fixing.md#continue-a-stopped-encode) them later.

- **Stay** goes back to the TUI.

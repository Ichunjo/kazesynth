# The CLI

Almost everything you can do in the TUI, you can also do with the `kaze` command.
This is useful in scripts, over SSH, or when you simply prefer the terminal.

`kaze --help` lists the commands, and `kaze <command> --help` describes one of them.

The CLI and the TUI work on the same jobs, so you can mix them freely.
Add jobs with `kaze add` and watch them in the TUI, or the other way around.

## Adding and running jobs

### `kaze add`

Puts the jobs of one or more job files in a queue.

```bash
kaze add ep01.toml ep02.toml --queue night
```

The jobs go to the queue given with `--queue`, or to the default queue without it.
If a tool that a job needs cannot be found, Kazé prints a warning, but it still adds the job,
so you can fix the path before the job starts.

`kaze add` only queues the jobs.
If a Kazé process is already running jobs, it starts them as soon as their queue allows.
Otherwise they wait for the next `kaze run` or for the TUI.

### `kaze batch`

Puts the jobs of a [job template](configuration/projects.md#job-templates) in a queue,
like `/batch` in the TUI.
It takes the name of the template,
then the values of its placeholders as `key=values`.

```bash
kaze batch show ep=01..12         # 12 jobs, ep from 01 to 12
kaze batch show ep=01..03,07,SP   # ranges and single values can mix
kaze batch show                   # find ep from the script files
```

Templates come from the project file of the current folder.
[Giving values](configuration/projects.md#giving-values) explains how the values work.

The jobs go to the queue given with `--queue`.
Without it, they go to the `queue` of the template, then to the default queue.
Like `kaze add`, it warns about missing tools and only queues the jobs.

### `kaze run`

`kaze run` runs the queued jobs until nothing more can run.
It accepts job files, like `kaze add`, and adds them first.
For a template, you add the jobs with `kaze batch`, then start `kaze run`.

```bash
kaze run                  # run the jobs already queued
kaze run ep01.toml        # add a job, then run the queue
kaze run --background     # run in a background process
kaze run --shutdown       # shut the computer down when the jobs are done
```

A plain `kaze run` works in your terminal and shows the progress there.

With `--background`, the jobs run in a background process instead,
which keeps going after you close the terminal and exits by itself when nothing is left to run.
If a Kazé process is already running jobs, `--background` simply adds the jobs to it.

With `--shutdown`, the computer shuts down once the jobs are done.
It works with or without `--background`, and also when the TUI started the process that runs the jobs:
`kaze run --background --shutdown` turns the option on in that process.
You can turn it off again with [`kaze shutdown off`](#stopping-and-shutting-down).
[Overnight encodes](queues.md#overnight-encodes) explains when the shutdown happens and how to cancel it.

### `kaze jobs`

`kaze jobs` lists the jobs with their state and their tasks, and the reason of any failure.
For a running task, it also shows the progress, as the TUI does:
the percentage, the frame count, the speed, the bitrate and the time left.

Its first line tells you whether a Kazé process is running jobs at the moment,
and whether it shuts the computer down when they are done.
`--queue` limits the list to one queue.

### `kaze log`

`kaze log` prints the log of a task, like the log panel of the TUI.
It takes a job ID, and if you want, the index of a task, as `kaze jobs` shows them.

```bash
kaze log 3            # the task of job 3 that matters most
kaze log 3 1          # task 1 of job 3
kaze log 3 --follow   # follow job 3 until it ends
```

Without a task, Kazé picks the one you most likely want to read:
the running task, or else the task that failed or was cancelled, or else the last task that has a log.
When the job failed, Kazé also prints the reason after the log,
because a job can fail before its first task, for example when its Python cannot be found.

With `--follow`, Kazé keeps printing the new lines as they come, from one task to the next, until the job ends.
++ctrl+c++ stops it earlier.

## Managing jobs

These commands take one or more job IDs, as `kaze jobs` shows them.
When a command cannot act on one of the jobs, it says why and goes on with the others,
then ends with an error code, so a script can notice it.

- `kaze cancel 3` cancels a pending or running job. A running job stops at once.
- `kaze pause 3` pauses the running encode of a job, like `p` in the TUI, and `kaze resume 3` lets it go on.
    The encoder simply waits, so nothing is lost.
    These two commands need a Kazé process that runs jobs.
- `kaze retry 3` makes a failed or cancelled job pending again.
    Tasks that are already done are skipped, so a job that failed during the mux does not encode its tracks again.
- `kaze continue 3` is like retry, but it keeps the part of the video that x264 or x265 already encoded,
    and encodes only the rest.
- `kaze patch 3 1200-1450 30000-30200` encodes a few frame ranges of a finished job again, then muxes again.
    The end of a range is its last frame, and a single number is one frame.

    [Fixing an encode](fixing.md) explains when to use retry, continue or patch, and their limits.

- `kaze remove 3` removes jobs that are not running, with their logs.
    The files they encoded stay where they are.
    With `kaze remove --done` instead of IDs, Kazé removes every job that is done.
- `kaze export 3 ep03.toml` writes a queued job back as a job file.
    Presets are written out in full, since the job holds its own copy of them.
    `--force` replaces an existing file.

## Queues

`kaze queue` shows all queues.
With a name,
it shows or changes one queue,
and creates it if it does not exist yet.

```bash
kaze queue                                            # show all queues
kaze queue night --concurrency 2 --on-failure continue
kaze queue night --on-done paused                     # pause the queue after its last job
kaze queue pause night                                # pause a queue
kaze queue resume night                               # resume a paused queue
kaze queue delete night                               # delete a queue
```

`--concurrency` is the number of jobs the queue runs at the same time.
`--on-failure` says what the queue does after a job fails:
- `stop` pauses the queue
- `continue` goes on with the next job

`--on-done` sets the state of the queue after its last job:
- `paused` pauses the queue, so the jobs you add later wait until you resume it
- `running` keeps the queue running

A queue can only be deleted when it has no jobs, and the default queue cannot be deleted.
A queue whose name is the same as a subcommand (`pause`, `resume`, `delete`) goes after `--`,
for example `kaze queue -- pause`.

[Queues and the background process](queues.md) has the details.

## Stopping and shutting down

`kaze stop` stops the Kazé process that runs jobs.
Its running jobs are cancelled, and the pending ones stay pending until the next `kaze run`, or until you open the TUI.

`kaze shutdown on` asks the Kazé process that runs jobs to shut the computer down once they are done,
like `/shutdown` in the TUI, and `kaze shutdown off` cancels that plan.
Without `on` or `off`, it tells you what is planned.
The command changes a process that is already running,
so to start jobs with the option on, you use `kaze run --shutdown` instead.
[Overnight encodes](queues.md#overnight-encodes) explains when the shutdown happens.

## Starting files

`kaze template` writes a file full of comments that list and explain every field,
so you start from a complete example instead of an empty file.

```bash
kaze template ep01.toml    # a job file
kaze template kaze.toml    # a project file, with presets and a job template
```

The name decides the kind of file.
`kaze.toml` gives a project file, and any other name gives a job file.
`--force` replaces an existing file.

## Checking a script

Three commands help when a script or an interpreter does not behave as expected.
They work without queues or a background process.

- `kaze env PYTHON` checks an interpreter, and prints its Python and VapourSynth versions.
- `kaze probe ep01.vpy` loads a script and prints its outputs as JSON,
    with the kind, format, size, frame rate and length of each one.
    `--arg key=value` passes a script argument, and `--python` picks the interpreter.

- `kaze encode` encodes one output of a script directly, without a job.
    It is handy to try encoder options on a short script.

    ```bash
    kaze encode ep01.vpy --node 0 --encoder x265 -o ep01.hevc --opt crf=16
    kaze encode ep01.vpy --node 0 --encoder x265 -o ep01.hevc -- --crf 16
    kaze encode ep01.vpy --node 0 --preset x265-slow -o ep01.hevc
    ```

    `--opt` takes an option as `key=value`, or a key alone for a flag, and arguments after `--` go to the encoder unchanged.
    `--binary` sets the encoder executable.
    `--preset NAME` uses a saved [preset](configuration/presets.md), global or of the project of the current folder,
    instead of `--encoder`. The preset gives the encoder, and `--opt`, `--binary`
    and the arguments after `--` adjust it, the same way a track adjusts a preset in a job file.

Unlike jobs, these three commands do not use `default_python`.
Without `--python`, they use a venv next to the script or in a parent folder.

## What only the TUI does

A few things have no command, because they are easier on a screen:
editing a queued job, moving it in its queue, and editors for presets and settings.

From the CLI, you can edit [`settings.toml`](configuration/settings.md) and the [preset files](configuration/presets.md) by hand.
To change a queued job, export it with `kaze export`, edit the file,
then replace the old job with `kaze remove` and `kaze add --queue NAME`.
The new job gets a new ID and goes to the end of its queue.

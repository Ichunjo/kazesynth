# Queues and the background process

## Queues

Every job waits in a queue.
A queue runs its jobs in order, and you decide how many of them it runs at the same time.

Most people only need the default queue, but separate queues are useful when you want different rules for different work,
for example a `night` queue that runs two encodes at once, or a queue for one show that you can pause on its own.

A queue is created the first time you add a job to it,
or with `kaze queue NAME`.
The queue named `default` always exists and cannot be deleted.
Other queues can be deleted once they have no jobs.

Each queue has four settings,
which you can change in the Queues screen of the TUI (`/queues`) or with `kaze queue NAME`.

| Setting     | Meaning                                                            | New queues        |
| ----------- | ------------------------------------------------------------------ | ----------------- |
| Concurrency | How many jobs of this queue run at the same time                   | 1                 |
| On failure  | What happens after a job fails, `stop` or `continue`               | from the settings |
| On done     | The state of the queue after its last job, `paused` or `running`   | from the settings |
| Paused      | A paused queue starts no new jobs                                  | not paused        |

With `on_failure = "stop"`, a failed job pauses its queue.
The jobs after it wait, so you can look at the problem before the next job runs into the same one.
When you are ready, you resume the queue with `kaze queue resume NAME`.
With `continue`, the queue moves on to the next job. A job that you cancel never pauses its queue.

On done says what a queue becomes once it has nothing left to do,
that is, when its last job ends, whatever its result, and no other job of the queue is pending or running.
With `running`, the default, the queue stays ready, and a job that you add later starts at once.
With `paused`, the queue pauses itself.

On top of the queues, the `max_parallel_jobs` [setting](configuration/settings.md) limits the number of jobs that run at the same time over all queues.
It is useful when several queues share one machine. The default, 0, means no limit.

Pausing a queue and pausing a job are different things.
A paused queue lets its running jobs finish and starts no new ones.
You pause and resume a queue in the Queues screen of the TUI (`/queues`)
or with `kaze queue pause NAME` and `kaze queue resume NAME`.
A paused job (`p` in the TUI, or `kaze pause`) stops sending frames to the encoder, which simply waits,
and goes on where it left off when you resume it (`p` again, or `kaze resume`).

## The process that runs jobs

At any moment, a single Kazé process runs the jobs.
The TUI and the CLI do not run jobs themselves.
They talk to that process.
This is why you can close the TUI while a job encodes, open it again an hour later, and find the job still running.

This process can start in three ways:

- **The TUI** starts it in the background when it opens, if it is not already running.
    When you quit while jobs are running, the TUI asks whether to keep them running in the background or stop them.
- **`kaze run --background`** starts it in the background too, adds the jobs you gave, and returns right away.
- **`kaze run`** runs the jobs in your terminal.
    It is the same work, but it ends when nothing more can run, or when you press ++ctrl+c++.

A background process exits by itself once no job is left to run and no TUI is connected to it.
Since only one process can run jobs, a second `kaze run` while another one is active stops with an error.
The TUI, `kaze add` or `kaze batch` can add jobs to the running one instead.

`kaze jobs` tells you whether a process is running and where.
`kaze stop` stops it.
Its running jobs are cancelled,
and its pending jobs wait for the next start.

The background process writes its own errors to `daemon.log`,
in the logs folder (see [Where Kazé looks](configuration/where-kaze-looks.md#kazes-own-files)).
If the TUI reports that the background process failed to start, this file says why.

## Overnight encodes

### Keep awake

Kazé keeps the computer awake while a job runs, so a long encode is not stopped by the sleep that follows a time without use.
The screen can still turn off.

If you close the lid of a laptop or choose Sleep yourself, the computer still goes to sleep, and the encode waits until it wakes up.
You can turn this off with the `keep_awake` [setting](configuration/settings.md),
or with the checkbox in the Settings screen of the TUI.

### Shutdown when done

Kazé can also shut the computer down when the jobs are done.
This is a choice for the current batch, not a setting, so that a quick job on another day never turns your computer off by surprise.
In the TUI, you turn it on or off with `/shutdown`, and the header shows "shuts down when done" while it is on.
You can also choose **Keep running, then shut down** when you quit.
From the command line, `kaze run --shutdown` starts the jobs with the option on,
and `kaze shutdown on` or `kaze shutdown off` changes it while they run.

The jobs are done when nothing is running and nothing more can start, so a paused queue counts as done.
Kazé only shuts down if at least one job has run while the option was on,
and never after you stop the jobs yourself, because it takes it that you are there.

The shutdown starts after 60 seconds, and you can cancel it with `shutdown /a` on Windows or `shutdown -c` on Linux.
On Linux, your user may need the right to shut the computer down.
If the system refuses, Kazé writes the error to `daemon.log`.

Kazé cannot shut down a Mac.

## When Kazé stops unexpectedly

If the process that runs jobs ends while a job is running,
for example after a crash or a power cut, the job is not lost.
The next time a process starts, it makes such jobs pending again, with the reason "Resumed: Kazé stopped unexpectedly while the job was running".
Tasks that were already done stay done, so the job starts again at the task that was interrupted.

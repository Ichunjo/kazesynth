"""Print the log of a task, or follow a job, like the log panel of the TUI."""

import asyncio
import sys
from pathlib import Path

from rich.text import Text

from ...model import JobRecord, State, TaskRecord
from ...paths import Paths
from ...scheduler import STOPPED
from ...store import Store
from ..console import err
from ..helpers import Context, is_process_running

FOLLOW_INTERVAL: float = 0.5
"""Seconds between two reads of the logs with --follow."""

ACTIVE = frozenset({State.PENDING, State.RUNNING})


async def log(job_id: int, task: int | None = None, /, *, follow: bool = False) -> int:
    """
    Print the log of a task of a job.

    Without a task, Kazé shows the running task, or else the task that failed, or else the last task with a log.

    ```bash
    kaze log 3            # the task of job 3 that matters most
    kaze log 3 0          # task 0 of job 3
    kaze log 3 --follow   # follow job 3 until it ends
    ```

    Args:
        job_id: ID of the job. `kaze jobs` shows the IDs.
        task: Index of the task, as `kaze jobs` shows it.
        follow: Print new lines as they come, through all the tasks, until the job ends. Ctrl+C stops.
    """
    ctx = Context.get()
    with ctx.store() as db:
        if (job := db.get_job(job_id)) is None:
            raise ValueError(f"Job {job_id} does not exist")

        indexes = [record.index for record in db.tasks(job_id)]
        # The sizes before the pick: a task that starts after this point is printed from its start.
        sizes = {i: _get_stat_size(ctx.paths.task_log(job_id, i)) for i in indexes}

        # The task to show: ``task``, else the running task, else the task that stopped, else the last with a log.
        if task is not None:
            if all(record.index != task for record in db.tasks(job_id)):
                raise ValueError(f"Job {job_id} has no task {task}")
            index = task
        else:
            index = _pick(ctx.paths, job_id, db.tasks(job_id))

        if follow:
            if job.state in ACTIVE and not await is_process_running():
                err.print("No Kazé process is running jobs. The log grows once kaze run or the TUI starts the job.")
            files = [task] if task is not None else indexes
            # The whole log of the picked task. For the others, only what is new, not the output of an earlier run.
            offsets = {i: 0 if i == index else sizes[i] for i in files}
            return await _follow(ctx.paths, db, job_id, offsets, index)

        path = None if index is None else ctx.paths.task_log(job_id, index)
        if path is not None and path.is_file():
            sys.stdout.write(path.read_text(encoding="utf-8", errors="replace"))
            _print_reason(job)
        else:
            _print_hints(db, job, index)
    return 0


def _pick(paths: Paths, job_id: int, tasks: list[TaskRecord]) -> int | None:
    # A run stops at its first task that is not done, so there is at most one stopped task.
    for states in ({State.RUNNING}, STOPPED):
        for record in tasks:
            if record.state in states:
                return record.index

    logged = [record.index for record in tasks if paths.task_log(job_id, record.index).is_file()]
    return logged[-1] if logged else None


async def _follow(paths: Paths, db: Store, job_id: int, offsets: dict[int, int], index: int | None) -> int:
    """Print the task logs from ``offsets`` (task index: byte offset) as they grow, until the job ends."""
    files = sorted(offsets)
    printed = hinted = False
    while True:
        # The state before the files: the logs are complete once the job has ended.
        job = db.get_job(job_id)
        ended = job is None or job.state not in ACTIVE
        for i in files:
            text, offsets[i] = _read_new(paths.task_log(job_id, i), offsets[i], whole=ended)
            if text:
                sys.stdout.write(text)
                sys.stdout.flush()
                printed = True

        if job is None:
            raise ValueError(f"Job {job_id} was removed")

        if ended:
            break

        if not printed and not hinted:
            _print_hints(db, job, index)
            hinted = True
        await asyncio.sleep(FOLLOW_INTERVAL)

    if printed or hinted:
        _print_reason(job)
    else:
        _print_hints(db, job, index)
    return 0


def _read_new(path: Path, offset: int, *, whole: bool) -> tuple[str, int]:
    """
    The text of ``path`` after ``offset``, and the new offset.
    Unless ``whole``, it stops after the last full line, so a line or a character is never cut.
    """
    try:
        with path.open("rb") as file:
            file.seek(offset)
            data = file.read()
    except FileNotFoundError:
        return "", offset
    if not whole:
        data = data[: data.rfind(b"\n") + 1]
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n"), offset + len(data)


def _get_stat_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _print_reason(job: JobRecord) -> None:
    # A job can fail before its first task, so the reason may not be in any log.
    if job.state in STOPPED and job.reason:
        err.print(Text(job.reason.strip(), "red" if job.state == State.FAILED else ""))


def _print_hints(db: Store, job: JobRecord, index: int | None) -> None:
    err.print(f"Job {job.id} has no log yet." if index is None else f"Task {index} of job {job.id} has no log yet.")
    if job.reason:
        err.print(Text(job.reason.strip(), "red" if job.state == State.FAILED else ""))
    elif job.state == State.PENDING:
        queue = db.get_queue(job.queue)
        if queue is not None and queue.paused:
            resume = f"kaze queue resume {queue.name}"
            err.print(f"Queue '{queue.name}' is paused. The job starts when it resumes ({resume}).")

from ...scheduler import Scheduler
from ..helpers import Context, load_jobs


def add(items: list[str], /, *, queue: str | None = None) -> int:
    """
    Add job files, or the jobs of a job template, to a queue.

    `kaze template FILE` writes a job file with comments to start from.
    `kaze export` writes a queued job as a job file.
    Job templates are in the `[jobs]` table of the kaze.toml or pyproject.toml of the current folder.
    `kaze template kaze.toml` writes a project file with comments.

    ```
    kaze add ep01.toml ep02.toml --queue night
    kaze add show ep=01..12     # the template "show", with ep from 01 to 12
    kaze add show ep=01..03,07  # ranges and lists can mix
    kaze add show               # find ep from the script files
    ```

    Args:
        items: Job files (TOML), or job template names followed by their key=values. Give one or more.
        queue: Queue for the jobs. Default: the queue of the template, then the default queue.
    """
    ctx = Context.get()
    jobs = load_jobs(ctx, items, queue)
    with ctx.store() as db:
        scheduler = Scheduler(db, ctx.settings, ctx.paths, ctx.worker)
        for job in jobs:
            job_id = scheduler.add_job(job.spec, job.queue)
            print(f"job {job_id}: {job.spec.name} ({job.source}) added to queue {job.queue}")
    return 0

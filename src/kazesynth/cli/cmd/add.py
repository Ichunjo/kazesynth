from pathlib import Path

from ...scheduler import Scheduler
from ..helpers import Context, load_specs


def add(job_files: list[Path], /, *, queue: str = "default") -> int:
    """
    Add job files to a queue.

    `kaze template FILE` writes a job file with comments to start from.
    `kaze export` writes a queued job as a job file.

    ```
    kaze add ep01.toml ep02.toml --queue night
    ```

    Args:
        job_files: Job files (TOML) to add. Give one or more.
        queue: Queue for the jobs.
    """
    ctx = Context.get()
    specs = load_specs(ctx, job_files)
    with ctx.store() as db:
        scheduler = Scheduler(db, ctx.settings, ctx.paths, ctx.worker)
        for path, spec in zip(job_files, specs, strict=True):
            job_id = scheduler.add_job(spec, queue)
            print(f"job {job_id}: {spec.name} ({path}) added to queue {queue}")
    return 0

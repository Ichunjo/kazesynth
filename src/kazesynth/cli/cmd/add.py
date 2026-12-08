from typing import Annotated

from cyclopts import Parameter

from ..helpers import Context, load_job_files, queue_jobs


async def add(files: list[str], /, *, queue: Annotated[str | None, Parameter(metavar="NAME")] = None) -> int:
    """
    Add job files to a queue.

    `kaze template FILE` writes a job file with comments to start from.
    `kaze export` writes a queued job as a job file.
    `kaze batch` adds the jobs of a job template.

    ```
    kaze add ep01.toml ep02.toml --queue night
    ```

    Args:
        files: Job files (TOML). Give one or more.
        queue: Queue for the jobs. Default: the default queue.
    """
    ctx = Context.get()
    jobs = load_job_files(ctx, files, queue)
    await queue_jobs(ctx, jobs)
    return 0

from typing import Annotated

from cyclopts import Parameter

from ..helpers import Context, load_template_jobs, queue_jobs


async def batch(template: str, /, *values: str, queue: Annotated[str | None, Parameter(metavar="NAME")] = None) -> int:
    """
    Add the jobs of a job template to a queue.

    Job templates are in the `[jobs]` table of the kaze.toml or pyproject.toml of the current folder.
    `kaze template kaze.toml` writes a project file with comments.

    ```
    kaze batch show ep=01..12         # 12 jobs, ep from 01 to 12
    kaze batch show ep=01..03,07,SP   # ranges and single values can mix
    kaze batch show ep=01..12 ver=v2  # one value goes to every job
    kaze batch show                   # find ep from the script files
    ```

    Args:
        template: Name of the job template.
        values: Values of the placeholders, as key=values. Without them, Kazé finds them from the script files.
        queue: Queue for the jobs. Default: the queue of the template, then the default queue.
    """
    ctx = Context.get()
    jobs = load_template_jobs(ctx, template, values, queue)
    await queue_jobs(ctx, jobs)
    return 0

import sys

from ...model import State
from ...scheduler import Scheduler
from ..helpers import Context


def remove(job_ids: list[int], /) -> int:
    """
    Remove jobs that are not running, with their logs.

    ```bash
    kaze remove 3 4
    ```

    Args:
        job_ids: IDs of the jobs to remove. `kaze jobs` shows the IDs.
    """
    ctx = Context.get()
    with ctx.store() as db:
        scheduler = Scheduler(db, ctx.settings, ctx.paths, ctx.worker)
        for job_id in job_ids:
            job = db.get_job(job_id)
            if job is None:
                print(f"job {job_id}: does not exist", file=sys.stderr)
            elif job.state == State.RUNNING:
                print(f"job {job_id}: running, cancel it first", file=sys.stderr)
            else:
                scheduler.remove_job(job_id)
                print(f"job {job_id}: removed")
    return 0

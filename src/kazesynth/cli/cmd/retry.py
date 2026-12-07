from ...scheduler import Scheduler
from ..helpers import Context


def retry(job_ids: list[int], /) -> int:
    """
    Make failed or cancelled jobs pending again.

    Done tasks are skipped.

    ```bash
    kaze retry 3 4
    ```

    Args:
        job_ids: IDs of the jobs to retry. `kaze jobs` shows the IDs.
    """
    ctx = Context.get()
    with ctx.store() as db:
        scheduler = Scheduler(db, ctx.settings, ctx.paths, ctx.worker)
        for job_id in job_ids:
            scheduler.retry_job(job_id)
            print(f"job {job_id}: pending (done tasks will be skipped)")
    return 0

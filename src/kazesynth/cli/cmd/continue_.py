from ...scheduler import Scheduler
from ..helpers import Context


def continue_(job_ids: list[int], /) -> int:
    """
    Like retry, but keep the video already encoded.

    Kazé makes failed or cancelled jobs pending again.
    A stopped x264 or x265 encode continues from its last complete GOP.
    Done tasks are skipped.

    ```bash
    kaze continue 3 4
    ```

    Args:
        job_ids: IDs of the jobs to continue. `kaze jobs` shows the IDs.
    """
    ctx = Context.get()
    with ctx.store() as db:
        scheduler = Scheduler(db, ctx.settings, ctx.paths, ctx.worker)
        for job_id in job_ids:
            scheduler.continue_job(job_id)
            print(f"job {job_id}: pending (stopped video encodes continue from their partial output)")
    return 0

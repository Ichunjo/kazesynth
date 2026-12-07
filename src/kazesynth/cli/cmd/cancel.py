import sys

from ...client import RemoteScheduler
from ...model import State
from ..helpers import Context


async def cancel(job_ids: list[int], /) -> int:
    """
    Cancel pending or running jobs.

    A running job stops at once.

    ```
    kaze cancel 3 4
    ```

    Args:
        job_ids: IDs of the jobs to cancel. `kaze jobs` shows the IDs.
    """
    ctx = Context.get()

    async with RemoteScheduler(ctx.paths) as client:
        connected = await client.connect(start=False) is not None

        with ctx.store() as db:
            for job_id in job_ids:
                job = db.get_job(job_id)
                if job is None or job.state not in {State.PENDING, State.RUNNING}:
                    print(f"job {job_id}: not pending or running, nothing to cancel", file=sys.stderr)
                    continue

                if connected:
                    # The process that runs jobs stops the job, or cancels it if it is pending.
                    await client.cancel_job(job_id)
                else:
                    # Nothing runs jobs. A "running" job was left by a crash.
                    db.set_job_state(job_id, State.CANCELLED, "Cancelled by the user")

                    for task in db.tasks(job_id):
                        if task.state == State.RUNNING:
                            db.set_task_state(job_id, task.index, State.CANCELLED, "Cancelled by the user")

                print(f"job {job_id}: cancelled")
    return 0

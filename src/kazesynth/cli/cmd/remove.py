from ...model import State
from ..helpers import Context, for_each_job


async def remove(job_ids: list[int], /) -> int:
    """
    Remove jobs that are not running, with their logs.

    ```bash
    kaze remove 3 4
    ```

    Args:
        job_ids: IDs of the jobs to remove. `kaze jobs` shows the IDs.
    """
    ctx = Context.get()
    async with ctx.job_control() as control:

        async def remove_one(job_id: int) -> str:
            with ctx.store() as db:
                job = db.get_job(job_id)
            if job is None:
                raise ValueError(f"Job {job_id} does not exist")
            if job.state == State.RUNNING:
                # Also a job left running by a crash: `kaze cancel` fixes it.
                raise ValueError(f"Job {job_id} is running; cancel it before removing it")
            await control.remove_job(job_id)  # the process that runs jobs checks again
            return "removed"

        return await for_each_job(job_ids, remove_one)

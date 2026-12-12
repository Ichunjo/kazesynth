from ...core.model import State
from ..helpers import Context, for_each_job


async def remove(job_ids: list[int] | None = None, /, *, done: bool = False) -> int:
    """
    Remove jobs that are not running, with their logs.

    ```bash
    kaze remove 3 4
    kaze remove --done
    ```

    Args:
        job_ids: IDs of the jobs to remove. `kaze jobs` shows the IDs.
        done: Remove every job that is done, instead of jobs given by ID.
    """
    if job_ids and done:
        raise ValueError("Pass job IDs or --done, not both")
    if not job_ids and not done:
        raise ValueError("Pass the IDs of the jobs to remove, or --done")

    ctx = Context.get()
    if done:
        with ctx.store() as db:
            job_ids = [job.id for job in db.list_jobs() if job.state == State.DONE]
        if not job_ids:
            print("No job is done, so nothing was removed")
            return 0

    async with ctx.job_control() as control:

        async def remove_one(job_id: int) -> str:
            with ctx.store() as db:
                job = db.get_job(job_id)
            if job is None:
                raise ValueError(f"Job {job_id} does not exist")
            if job.state == State.RUNNING:
                # Also a job left running by a crash: `kaze cancel` fixes it.
                raise ValueError(f"Job {job_id} is running; cancel it before removing it")
            if done and job.state != State.DONE:
                raise ValueError(f"Job {job_id} is no longer done, so it stays")  # retried or patched meanwhile
            await control.remove_job(job_id)  # the process that runs jobs checks again
            return "removed"

        return await for_each_job(job_ids or (), remove_one)

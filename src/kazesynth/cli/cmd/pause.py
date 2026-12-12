"""Pause and resume the running encode of a job, like `p` in the TUI."""

from ...core.exception import DaemonError
from ...ipc.client import RemoteScheduler
from ..helpers import Context, for_each_job

NOT_RUNNING_JOBS = "No Kazé process is running jobs."


async def pause(job_ids: list[int], /) -> int:
    """
    Pause the running encode of jobs.

    The encoder waits, and its progress is kept.
    A mux cannot pause, it is short.

    ```bash
    kaze pause 3
    ```

    Args:
        job_ids: IDs of the running jobs to pause. `kaze jobs` shows the IDs.
    """
    async with RemoteScheduler(Context.get().paths) as client:
        if await client.connect(start=False) is None:
            raise DaemonError(NOT_RUNNING_JOBS)

        async def pause_one(job_id: int) -> str:
            if not client.is_active(job_id):
                raise ValueError(f"Job {job_id} is not running")
            await client.pause_job(job_id)
            return "paused"

        return await for_each_job(job_ids, pause_one)


async def resume(job_ids: list[int], /) -> int:
    """
    Resume paused jobs.

    ```bash
    kaze resume 3
    ```

    Args:
        job_ids: IDs of the paused jobs to resume. `kaze jobs` shows the IDs.
    """
    async with RemoteScheduler(Context.get().paths) as client:
        if await client.connect(start=False) is None:
            raise DaemonError(NOT_RUNNING_JOBS)

        async def resume_one(job_id: int) -> str:
            if not client.is_active(job_id):
                raise ValueError(f"Job {job_id} is not running")
            if not client.is_paused(job_id):
                raise ValueError(f"Job {job_id} is not paused")

            await client.resume_job(job_id)
            return "resumed"

        return await for_each_job(job_ids, resume_one)

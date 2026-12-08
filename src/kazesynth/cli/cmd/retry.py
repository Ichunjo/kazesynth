from ..helpers import Context, for_each_job


async def retry(job_ids: list[int], /) -> int:
    """
    Make failed or cancelled jobs pending again.

    Done tasks are skipped.

    ```bash
    kaze retry 3 4
    ```

    Args:
        job_ids: IDs of the jobs to retry. `kaze jobs` shows the IDs.
    """
    async with Context.get().job_control() as control:

        async def retry_one(job_id: int) -> str:
            await control.retry_job(job_id)
            return "pending (done tasks will be skipped)"

        return await for_each_job(job_ids, retry_one)

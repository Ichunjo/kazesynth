from ..helpers import Context, for_each_job


async def continue_(job_ids: list[int], /) -> int:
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
    async with Context.get().job_control() as control:

        async def continue_one(job_id: int) -> str:
            await control.continue_job(job_id)
            return "pending (stopped video encodes continue from their partial output)"

        return await for_each_job(job_ids, continue_one)

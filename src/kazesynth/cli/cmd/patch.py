from ...run.patching import parse_ranges
from ..helpers import Context


async def patch(job_id: int, ranges: list[str], /) -> int:
    """
    Encode frame ranges of a finished job again, then mux it again.

    Each range grows to the IDR frames around it.
    Done audio tasks are kept.

    ```bash
    kaze patch 3 1200-1450 30000-30200
    ```

    Args:
        job_id: ID of the job to patch. `kaze jobs` shows the IDs.
        ranges: Frames to encode again, like 1200-1450. The end is the last frame, as in KAZE_ZONES.
    """
    frames = parse_ranges(" ".join(ranges))
    async with Context.get().job_control() as control:
        await control.patch_job(job_id, frames)

    print(f"job {job_id}: pending (frames {', '.join(map(str, frames))} will be encoded again)")
    return 0

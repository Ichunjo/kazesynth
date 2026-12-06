from ...patching import parse_ranges
from ...scheduler import Scheduler
from ..helpers import Context


def patch(job_id: int, ranges: list[str], /) -> int:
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
    ctx = Context.get()
    frames = parse_ranges(" ".join(ranges))
    with ctx.store() as db:
        Scheduler(db, ctx.settings, ctx.paths, ctx.worker).patch_job(job_id, frames)
    print(f"job {job_id}: pending (frames {', '.join(map(str, frames))} will be encoded again)")
    return 0

from pathlib import Path

from ...config.jobfile import write_job_file
from ..helpers import Context


def export(job_id: int, file: Path, /, *, force: bool = False) -> int:
    """
    Write a queued job as a job file.

    ```bash
    kaze export 3 ep03.toml
    ```

    Args:
        job_id: ID of the job to export. `kaze jobs` shows the IDs.
        file: Job file (TOML) to write.
        force: Replace the file if it exists.
    """
    with Context.get().store() as db:
        job = db.get_job(job_id)
    if job is None:
        raise ValueError(f"Job {job_id} does not exist")
    if file.exists() and not force:
        raise ValueError(f"{file} already exists. Use --force to replace it.")
    write_job_file(job.spec, file)
    print(f"job {job_id}: written to {file}")
    return 0

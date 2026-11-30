from pathlib import Path

from ...client import RemoteScheduler
from ...model import JobSpec
from ...server import serve_jobs
from ..helpers import Context, Printer, load_specs


async def run(*job_files: Path, queue: str = "default", background: bool = False) -> int:
    """
    Run queued jobs until nothing more can run.

    `kaze template FILE` writes a job file with comments to start from.

    ```bash
    kaze run                # run the jobs already queued
    kaze run ep01.toml      # add a job, then run the queue
    kaze run --background   # run them in the background; you can close the terminal
    ```

    While it runs, the TUI and `kaze stop` can talk to it.

    Args:
        job_files: Job files (TOML) to add before the run. Optional.
        queue: Queue for the added job files.
        background: Run the jobs in a background process, which exits when nothing more can run.
            If a Kazé process is already running jobs, the job files are added to it.
    """
    ctx = Context.get()
    specs = load_specs(ctx, job_files)
    if background:
        return await _run_in_background(ctx, specs, queue)

    printer = Printer()
    jobs = [(spec, queue) for spec in specs]
    await serve_jobs(ctx.paths, ctx.settings, ctx.worker, background=False, jobs=jobs, on_event=printer.scheduler_event)
    printer.finish()
    return 0


async def _run_in_background(ctx: Context, specs: list[JobSpec], queue: str) -> int:
    async with RemoteScheduler(ctx.paths) as client:
        info = await client.connect(start=True)
        for spec in specs:
            job_id = await client.add_job(spec, queue)
            print(f"job {job_id}: {spec.name} added to queue {queue}")

    where = "in the background" if info.background else "in another terminal"
    print(f"Kazé runs the jobs {where} (pid {info.pid}). `kaze jobs` lists them; `kaze stop` stops them.")
    return 0

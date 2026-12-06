from rich.text import Text

from ...client import RemoteScheduler
from ...server import serve_jobs
from ..helpers import Context, LoadedJob, Printer, load_jobs


async def run(*items: str, queue: str | None = None, background: bool = False) -> int:
    """
    Run queued jobs until nothing more can run.

    `kaze template FILE` writes a job file with comments to start from.

    ```bash
    kaze run                # run the jobs already queued
    kaze run ep01.toml      # add a job, then run the queue
    kaze run show ep=01..12 # add the jobs of the job template "show", then run the queue
    kaze run --background   # run them in the background; you can close the terminal
    ```

    While it runs, the TUI and `kaze stop` can talk to it.

    Args:
        items: Job files (TOML), or job template names followed by their key=values, to add before the run. Optional.
        queue: Queue for the added jobs. Default: the queue of the template, then the default queue.
        background: Run the jobs in a background process, which exits when nothing more can run.
            If a Kazé process is already running jobs, the jobs are added to it.
    """
    ctx = Context.get()
    jobs = load_jobs(ctx, items, queue)
    if background:
        return await _run_in_background(ctx, jobs)

    with Printer() as p:
        for job in jobs:
            p.line(Text.assemble((job.spec.name, "bold"), f" ({job.source}): queue {job.queue}"))

        await serve_jobs(
            ctx.paths,
            ctx.settings,
            ctx.worker,
            background=False,
            jobs=[(job.spec, job.queue) for job in jobs],
            on_event=p.scheduler_event,
        )
    return 0


async def _run_in_background(ctx: Context, jobs: list[LoadedJob]) -> int:
    async with RemoteScheduler(ctx.paths) as client:
        info = await client.connect(start=True)
        for job in jobs:
            job_id = await client.add_job(job.spec, job.queue)
            print(f"job {job_id}: {job.spec.name} ({job.source}) added to queue {job.queue}")

    where = "in the background" if info.background else "in another terminal"
    print(f"Kazé runs the jobs {where} (pid {info.pid}). `kaze jobs` lists them; `kaze stop` stops them.")
    return 0

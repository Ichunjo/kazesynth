from typing import Annotated

from cyclopts import Parameter
from rich.text import Text

from ...ipc import power
from ...ipc.client import RemoteScheduler
from ...ipc.server import serve_jobs
from ..helpers import Context, LoadedJob, Printer, load_job_files


async def run(
    *files: str,
    queue: Annotated[str | None, Parameter(metavar="NAME")] = None,
    background: bool = False,
    shutdown: bool = False,
) -> int:
    """
    Run queued jobs until nothing more can run.

    `kaze template FILE` writes a job file with comments to start from.
    To run the jobs of a job template, add them with `kaze batch` first.

    ```bash
    kaze run                # run the jobs already queued
    kaze run ep01.toml      # add a job, then run the queue
    kaze run --background   # run them in the background; you can close the terminal
    kaze run --shutdown     # shut the computer down when the jobs are done
    ```

    While it runs, the TUI and `kaze stop` can talk to it.

    Args:
        files: Job files (TOML) to add before the run. Optional.
        queue: Queue for the added jobs. Default: the default queue.
        background: Run the jobs in a background process, which exits when nothing more can run.
            If a Kazé process is already running jobs, the jobs are added to it.
        shutdown: Shut the computer down when all jobs are done, after a job has run. Windows and Linux only.
    """
    if shutdown and not power.can_shut_down():
        raise ValueError(power.SHUTDOWN_UNSUPPORTED)

    ctx = Context.get()
    jobs = load_job_files(ctx, files, queue)
    if background:
        return await _run_in_background(ctx, jobs, shutdown=shutdown)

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
            shutdown_when_done=shutdown,
        )
    return 0


async def _run_in_background(ctx: Context, jobs: list[LoadedJob], *, shutdown: bool) -> int:
    async with RemoteScheduler(ctx.paths) as client:
        info = await client.connect(start=True)
        for job in jobs:
            job_id = await client.add_job(job.spec, job.queue)
            print(f"job {job_id}: {job.spec.name} ({job.source}) added to queue {job.queue}")
        if shutdown:
            await client.set_shutdown_when_done(enabled=True)
            print("The computer shuts down when all jobs are done.")

    where = "in the background" if info.background else "in another terminal"
    print(f"Kazé runs the jobs {where} (pid {info.pid}). `kaze jobs` lists them; `kaze stop` stops them.")
    return 0

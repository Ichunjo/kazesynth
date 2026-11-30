from ...client import RemoteScheduler
from ...exception import DaemonError
from ...paths import Paths
from ..helpers import Context


async def jobs(*, queue: str | None = None) -> int:
    """
    List jobs and their tasks.
    The first line says whether a Kazé process is running jobs.

    Args:
        queue: Only list the jobs of this queue.
    """
    ctx = Context.get()
    print(await _status(ctx.paths))

    with ctx.store() as db:
        for job in db.list_jobs(queue):
            print(f"{job.id:>4}  {job.state:<9}  [{job.queue}]  {job.spec.name}")
            for task in db.tasks(job.id):
                print(f"        {task.index}. {task.state:<9}  {task.kind:<5}  {task.label}")
            if job.reason:
                print("        " + job.reason.replace("\n", "\n        "))
    return 0


async def _status(paths: Paths) -> str:
    async with RemoteScheduler(paths) as client:
        try:
            info = await client.connect(start=False)
        except DaemonError as error:
            return str(error)
    if info is None:
        return "No Kazé process is running jobs. Pending jobs start with `kaze run` or the TUI."
    where = "in the background" if info.background else "in a terminal (`kaze run`)"
    return f"Kazé is running jobs {where} (pid {info.pid})."

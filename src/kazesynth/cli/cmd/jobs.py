from typing import Annotated

from cyclopts import Parameter
from rich.text import Text

from ...client import RemoteScheduler
from ...exception import DaemonError
from ...model import State
from ...paths import Paths
from ..console import out, styled_state
from ..helpers import Context


async def jobs(*, queue: Annotated[str | None, Parameter(metavar="NAME")] = None) -> int:
    """
    List jobs and their tasks.

    The first line says whether a Kazé process is running jobs.

    Args:
        queue: Only list the jobs of this queue.
    """
    ctx = Context.get()
    out.print(await _status(ctx.paths))

    with ctx.store() as db:
        for job in db.list_jobs(queue):
            name = Text(job.spec.name, "bold")
            out.print(Text.assemble(f"{job.id:>4}  ", styled_state(job.state, 9), f"  [{job.queue}]  ", name))
            for task in db.tasks(job.id):
                state = styled_state(task.state, 9)
                out.print(Text.assemble(f"        {task.index}. ", state, f"  {task.kind:<5}  {task.label}"))
            if job.reason:
                reason = "        " + job.reason.replace("\n", "\n        ")
                out.print(Text(reason, "red" if job.state == State.FAILED else ""))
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

from typing import Annotated

from cyclopts import Parameter
from rich.text import Text

from ...core.exception import DaemonError
from ...core.model import State
from ...ipc.client import RemoteScheduler
from ...ipc.live import LOADING_SCRIPT, LiveState
from ..console import out, styled_reason, styled_state
from ..helpers import Context


async def jobs(*, queue: Annotated[str | None, Parameter(metavar="NAME")] = None) -> int:
    """
    List jobs and their tasks, with the progress of running tasks.

    The first line says whether a Kazé process is running jobs.

    Args:
        queue: Only list the jobs of this queue.
    """
    ctx = Context.get()
    with ctx.store() as db:
        listed = [(job, db.tasks(job.id)) for job in db.list_jobs(queue)]

    live = LiveState()
    async with RemoteScheduler(ctx.paths, on_event=live.apply) as client:
        try:
            info = await client.connect(start=False)
        except DaemonError as error:
            status = str(error)
        else:
            if info is None:
                status = "No Kazé process is running jobs. Pending jobs start with `kaze run` or the TUI."
            else:
                where = "in the background" if info.background else "in a terminal (`kaze run`)"
                status = f"Kazé is running jobs {where} (pid {info.pid})."

        if client.shutdown_when_done:
            status += " It shuts the computer down when the jobs are done."
        paused = {job.id for job, _ in listed if client.is_paused(job.id)}
    out.print(status)

    for job, tasks in listed:
        name = Text(job.spec.name, "bold")
        header = Text.assemble(f"{job.id:>4}  ", styled_state(job.state, 9), f"  [{job.queue}]  ", name)
        if live.is_loading(job.id):
            header.append(f"  {LOADING_SCRIPT}")
        out.print(header)
        for task in tasks:
            line = Text.assemble(
                f"        {task.index}. ", styled_state(task.state, 9), f"  {task.kind:<5}  {task.label}"
            )
            progress = live.get(job.id)
            # The progress can still be the one of the task before, so the index must match.
            if task.state == State.RUNNING and progress is not None and progress.index == task.index:
                line.append(f"  {progress.text(paused=job.id in paused)}")
                if job.id in paused:
                    line.append_text(Text.assemble("  ", styled_state("paused")))
            out.print(line)
        if job.reason:
            reason = "        " + job.reason.replace("\n", "\n        ")
            out.print(styled_reason(job.state, reason))
    return 0

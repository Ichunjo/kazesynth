"""The background process. The TUI and `kaze run --background` start it. Hidden from the help."""

import os

from ...core.events import SchedulerEvent, TaskOutput
from ...ipc.server import LOCK_WAIT, serve_jobs
from ..helpers import Context, Printer


async def daemon(*, grace: float = 10.0) -> int:
    """
    Run jobs in the background.
    Exit when nothing can run and no client is connected.

    Output goes to stderr, which is `daemon.log` when the TUI starts this command.

    Args:
        grace: Seconds an idle process waits for a client before it exits.
    """
    ctx = Context.get()
    printer = Printer(timestamps=True)

    def log(event: SchedulerEvent) -> None:
        if not isinstance(event, TaskOutput):  # progress and tool output are in the task logs
            printer.scheduler_event(event)

    with printer:
        printer.line(f"=== started (pid {os.getpid()})")
        try:
            await serve_jobs(
                ctx.paths,
                ctx.settings,
                ctx.worker,
                background=True,
                grace=grace,
                on_event=log,
                lock_wait=LOCK_WAIT,
            )
        finally:
            printer.line(f"=== stopped (pid {os.getpid()})")
    return 0

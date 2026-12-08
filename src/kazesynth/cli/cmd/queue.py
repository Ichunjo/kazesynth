from cyclopts import App
from rich.text import Text

from ...model import OnFailure, QueueRecord
from ..console import out, styled_state
from ..helpers import Context

queue_app = App(name="queue", help="Show queues, or change, pause, resume or delete one queue.")


@queue_app.default
async def show(
    name: str | None = None,
    /,
    *,
    concurrency: int | None = None,
    on_failure: OnFailure | None = None,
) -> int:
    """
    Show queues, or change one queue.

    ```bash
    kaze queue      # show all queues
    kaze queue night --concurrency 2 --on-failure continue
    ```

    Args:
        name: Queue to show or change. It is created if it does not exist.
            A queue named like a subcommand (`pause`, `resume`, `delete`) goes after `--`: `kaze queue -- pause`.
        concurrency: Number of jobs the queue runs at the same time.
        on_failure: What the queue does after a job fails.
    """
    ctx = Context.get()
    if name is not None:
        with ctx.store() as db:
            db.ensure_queue(name, on_failure=ctx.settings.on_failure)
        if concurrency is not None or on_failure is not None:
            # The process that runs jobs applies the change at once. A wrong value fails before any change.
            async with ctx.job_control() as control:
                await control.update_queue(name, concurrency=concurrency, on_failure=on_failure)

    with ctx.store() as db:
        queues = db.list_queues()
    for item in queues:
        if name is None or item.name == name:
            _print(item)
    return 0


@queue_app.command
async def pause(name: str, /) -> int:
    """
    Pause a queue. It starts no new jobs until you resume it.

    ```bash
    kaze queue pause night
    ```

    Args:
        name: Queue to pause. It is created if it does not exist.
    """
    await _set_paused(name, paused=True)
    return 0


@queue_app.command
async def resume(name: str, /) -> int:
    """
    Resume a paused queue.

    ```bash
    kaze queue resume night
    ```

    Args:
        name: Queue to resume. It is created if it does not exist.
    """
    await _set_paused(name, paused=False)
    return 0


@queue_app.command
def delete(name: str, /) -> int:
    """
    Delete a queue. It must have no jobs. The default queue cannot be deleted.

    ```bash
    kaze queue delete night
    ```

    Args:
        name: Queue to delete.
    """
    with Context.get().store() as db:
        db.delete_queue(name)
    print(f"queue {name}: deleted")
    return 0


async def _set_paused(name: str, *, paused: bool) -> None:
    ctx = Context.get()
    with ctx.store() as db:
        db.ensure_queue(name, on_failure=ctx.settings.on_failure)

    # The process that runs jobs applies the change at once.
    async with ctx.job_control() as control:
        await control.set_queue_paused(name, paused=paused)

    with ctx.store() as db:
        queue = db.get_queue(name)

    assert queue is not None
    _print(queue)


def _print(queue: QueueRecord) -> None:
    state = styled_state("paused" if queue.paused else "running")
    details = f", concurrency {queue.concurrency}, on failure: {queue.on_failure}"
    out.print(Text.assemble(f"{queue.name}: ", state, details))

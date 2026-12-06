from typing import Annotated

from cyclopts import Parameter
from rich.text import Text

from ...model import OnFailure
from ..console import out, styled_state
from ..helpers import Context


def queue(
    name: str | None = None,
    /,
    *,
    concurrency: int | None = None,
    on_failure: OnFailure | None = None,
    paused: Annotated[bool | None, Parameter(name="--pause", negative="--resume")] = None,
    delete: bool = False,
) -> int:
    """
    Show queues, or change or delete one queue.

    ```bash
    kaze queue      # show all queues
    kaze queue night --concurrency 2 --on-failure continue
    kaze queue night --pause
    kaze queue night --delete
    ```

    Args:
        name: Queue to show or change. It is created if it does not exist.
        concurrency: Number of jobs the queue runs at the same time.
        on_failure: What the queue does after a job fails.
        paused: Pause or resume the queue.
        delete: Delete the queue. It must have no jobs. The default queue cannot be deleted.
    """
    ctx = Context.get()
    with ctx.store() as db:
        if delete:
            if name is None:
                raise ValueError("--delete needs a queue name")
            if concurrency is not None or on_failure is not None or paused is not None:
                raise ValueError("--delete cannot be used with other options")
            db.delete_queue(name)
            print(f"queue {name}: deleted")
            return 0
        if name is not None:
            db.ensure_queue(name, on_failure=ctx.settings.on_failure)
            db.update_queue(name, concurrency=concurrency, on_failure=on_failure, paused=paused)
        for item in db.list_queues():
            if name is None or item.name == name:
                state = styled_state("paused" if item.paused else "running")
                details = f", concurrency {item.concurrency}, on failure: {item.on_failure}"
                out.print(Text.assemble(f"{item.name}: ", state, details))
    return 0

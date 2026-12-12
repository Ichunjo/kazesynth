from typing import Final, Literal

from ...core.exception import DaemonError
from ...ipc import power
from ...ipc.client import RemoteScheduler
from ..helpers import Context

ON: Final = "The computer shuts down when all jobs are done."
OFF: Final = "The computer does not shut down when the jobs are done."


async def shutdown(state: Literal["on", "off"] | None = None, /) -> int:
    """
    Show or change the shutdown when all jobs are done.

    It changes the Kazé process that runs jobs. `kaze run --shutdown` starts one with it on.

    ```bash
    kaze shutdown       # show it
    kaze shutdown on
    kaze shutdown off
    ```

    Args:
        state: on or off. Without it, show the current state.
    """
    if state == "on" and not power.can_shut_down():
        raise ValueError(power.SHUTDOWN_UNSUPPORTED)

    async with RemoteScheduler(Context.get().paths) as client:
        if await client.connect(start=False) is None:
            if state == "on":
                raise DaemonError(
                    "No Kazé process is running jobs. "
                    "kaze run --shutdown starts one that shuts the computer down when its jobs are done."
                )
            print("No Kazé process is running jobs.")
            return 0

        if state is not None:
            await client.set_shutdown_when_done(enabled=state == "on")
            print(ON if state == "on" else OFF)
        else:
            print(ON if client.shutdown_when_done else OFF)
    return 0

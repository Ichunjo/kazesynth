from ...core.paths import default_paths
from ...ipc.client import RemoteScheduler


async def stop() -> int:
    """
    Stop the Kazé process that runs jobs.

    Its running jobs are cancelled.
    Pending jobs stay pending. They start with the next `kaze run` or when the TUI opens.
    """
    async with RemoteScheduler(default_paths()) as client:
        info = await client.connect(start=False)
        if info is None:
            print("No Kazé process is running jobs.")
            return 0
        await client.stop()
    print(f"Stopped the Kazé process that was running jobs (pid {info.pid}).")
    return 0

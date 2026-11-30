class ConfigError(Exception):
    """A TOML file has a missing or invalid value."""


class AlreadyRunningError(Exception):
    """Another Kazé process is running jobs."""


class DaemonError(Exception):
    """The process that runs jobs cannot be reached or started. The message says why."""


class TaskFailedError(Exception):
    """A task cannot run (bad node, missing binary...). The message is the reason."""


class WorkerError(Exception):
    """The worker failed or could not be used."""

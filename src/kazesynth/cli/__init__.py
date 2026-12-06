import sys

from cyclopts import App, Parameter

from ..config import ConfigError
from ..exception import AlreadyRunningError, DaemonError
from ..workerio import WorkerError
from .cmd.add import add
from .cmd.cancel import cancel
from .cmd.continue_ import continue_
from .cmd.daemon import daemon
from .cmd.encode import encode
from .cmd.env import env
from .cmd.export import export
from .cmd.jobs import jobs
from .cmd.patch import patch
from .cmd.probe import probe
from .cmd.queue import queue
from .cmd.remove import remove
from .cmd.retry import retry
from .cmd.run import run
from .cmd.stop import stop
from .cmd.template import template
from .cmd.tui import tui

app = App(
    name="kaze",
    help="Manage VapourSynth encode jobs. Run without arguments for the TUI.",
    result_action="return_value",  # main() returns the exit code, so tests can call it
    default_parameter=Parameter(negative=""),  # no --no-force or --empty-arg flags
)

app.default(tui)
for cmd in (add, run, stop, jobs, retry, patch, cancel, remove, export, template, queue, env, probe, encode):
    app.command(cmd, name=cmd.__name__)
app.command(continue_, name="continue")
app.command(daemon, name="daemon", show=False)  # started by the TUI and `kaze run --background`


def main(argv: list[str] | None = None) -> int:
    try:
        result = app(argv)  # None means sys.argv[1:]
    except (WorkerError, ConfigError, ValueError, AlreadyRunningError, DaemonError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    return result if isinstance(result, int) else 0  # --help and --version return None


if __name__ == "__main__":
    sys.exit(main())

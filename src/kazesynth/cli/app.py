from cyclopts import App, Group, Parameter

from ..config import ConfigError
from ..exception import AlreadyRunningError, DaemonError
from ..workerio import WorkerError
from .cmd.add import add
from .cmd.batch import batch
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
from .console import err, error, out

app = App(
    name="kaze",
    help="Manage VapourSynth encode jobs. Run without arguments for the TUI.",
    help_epilogue="Documentation: https://ichunjo.github.io/kazesynth/cli/",
    result_action="return_value",  # main() returns the exit code, so tests can call it
    default_parameter=Parameter(negative="", show_default=False),
    version_flags=["--version", "-V"],
    console=out,
    error_console=err,
)

app.default(tui)
# The help lists the commands in these groups, in the order of a normal workflow.
for group, commands in (
    (Group("Run jobs", sort_key=1), (template, add, batch, run, jobs, stop)),
    (Group("Manage jobs", sort_key=2), (cancel, retry, continue_, patch, remove, export)),
    (Group("Queues", sort_key=3), (queue,)),
    (Group("Check a script", sort_key=4), (env, probe, encode)),
):
    for order, cmd in enumerate(commands):
        app.command(cmd, group=group, sort_key=order)
app.command(daemon, name="daemon", show=False)  # started by the TUI and `kaze run --background`

options = Group("Options", sort_key=5)
app["--help"].group = options
app["--help"].help = "Show this help and exit."
app["--version"].group = options
app["--version"].help = "Show the version and exit."


def main(argv: list[str] | None = None) -> int:
    try:
        result = app(argv)  # None means sys.argv[1:]
    except (WorkerError, ConfigError, ValueError, AlreadyRunningError, DaemonError) as exc:
        error(str(exc))
        return 1
    except KeyboardInterrupt:
        err.print("\ninterrupted")
        return 130
    return result if isinstance(result, int) else 0  # --help and --version return None

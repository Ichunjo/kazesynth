from typing import Annotated

from cyclopts import App, Group, Parameter

from ..core import KazeError
from .cmd.add import add
from .cmd.batch import batch
from .cmd.cancel import cancel
from .cmd.continue_ import continue_
from .cmd.daemon import daemon
from .cmd.encode import encode
from .cmd.env import env
from .cmd.export import export
from .cmd.jobs import jobs
from .cmd.log import log
from .cmd.patch import patch
from .cmd.pause import pause, resume
from .cmd.probe import probe
from .cmd.queue import queue_app
from .cmd.remove import remove
from .cmd.retry import retry
from .cmd.run import run
from .cmd.shutdown import shutdown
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
    (Group("Run jobs", sort_key=1), (template, add, batch, run, jobs, log, stop, shutdown)),
    (Group("Manage jobs", sort_key=2), (cancel, pause, resume, retry, continue_, patch, remove, export)),
    (Group("Check a script", sort_key=4), (env, probe, encode)),
):
    for order, cmd in enumerate(commands):
        app.command(cmd, group=group, sort_key=order)
app.command(queue_app)  # a sub-app carries its own group
queue_app.group = Group("Queues", sort_key=3)
app.command(daemon, name="daemon", show=False)  # started by the TUI and `kaze run --background`

options = Group("Options", sort_key=5)
app["--help"].group = options
app["--help"].help = "Show this help and exit."
app["--version"].group = options
app["--version"].help = "Show the version and exit."


@app.command(group=options)
def version() -> None:
    """Show the version and exit"""
    app.version_print()


@app.command(group=options)
def help(*command: Annotated[str, Parameter(show=False)]) -> None:
    """Print this message or the help of the given subcommand(s)"""
    app.help_print(command)


def main(argv: list[str] | None = None) -> int:
    try:
        result = app(argv)  # None means sys.argv[1:]
    except (ValueError, KazeError) as exc:
        error(str(exc))
        return 1
    except KeyboardInterrupt:
        err.print("\ninterrupted")
        return 130
    return result if isinstance(result, int) else 0  # --help and --version return None

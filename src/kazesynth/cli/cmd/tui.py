import os
from typing import Annotated

from cyclopts import Parameter


def tui(*, weeb: Annotated[bool, Parameter(alias="weeaboo", env_var="KAZE_WEEB", show=False)] = False) -> int:
    from ...ui import run_tui  # only the TUI needs Textual, so the CLI commands start fast

    if weeb:
        os.environ["KAZE_WEEB"] = "1"

    return run_tui()

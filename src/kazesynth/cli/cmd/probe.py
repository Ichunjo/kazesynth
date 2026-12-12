import json
from pathlib import Path
from typing import Annotated

from cyclopts import Parameter
from rich.text import Text

from ...run.workerio import probe as probe_script
from ..console import err
from ..helpers import Context, resolve_python, script_args


async def probe(
    script: Path,
    /,
    *,
    python: Path | None = None,
    arg: Annotated[list[str] | None, Parameter(metavar="KEY=VALUE")] = None,
) -> int:
    """
    Print the outputs of a script.

    Args:
        script: VapourSynth script.
        python: Interpreter to use. By default, a venv next to the script.
        arg: Script argument as key=value. Repeat for more arguments.
    """
    args = script_args(arg)
    script_python = resolve_python(script, python)

    outputs, logs = await probe_script(script_python, Context.get().worker, script, args)

    for line in logs:
        err.print(Text(f"[script] {line}", "dim"))

    print(json.dumps(list(outputs.values()), indent=2))
    return 0

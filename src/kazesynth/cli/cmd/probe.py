import asyncio
import json
import sys
from pathlib import Path

from ...workerio import probe as probe_script
from ..helpers import Context, resolve_python, script_args


def probe(script: Path, /, *, python: Path | None = None, arg: list[str] | None = None) -> int:
    """
    Print the outputs of a script (test command).

    Args:
        script: VapourSynth script.
        python: Interpreter to use. By default, a venv next to the script.
        arg: Script argument as key=value. Repeat for more arguments.
    """
    args = script_args(arg)
    script_python = resolve_python(script, python)
    outputs, logs = asyncio.run(probe_script(script_python, Context.get().worker, script, args))
    for line in logs:
        print(f"[script] {line}", file=sys.stderr)
    print(json.dumps(list(outputs.values()), indent=2))
    return 0

from pathlib import Path

from ... import envs
from ..helpers import Context


async def env(python: Path, /) -> int:
    """
    Validate a Python interpreter (test command).

    Args:
        python: Interpreter to validate.
    """
    info = await envs.validate(python, Context.get().worker)
    print(f"Python {info.python_version}, VapourSynth {info.vapoursynth_version} (API {info.vapoursynth_api})")
    return 0

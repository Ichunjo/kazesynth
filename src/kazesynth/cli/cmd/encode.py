import asyncio
import sys
from pathlib import Path
from typing import Annotated

from cyclopts import Parameter

from ...adapters import ADAPTERS, OptionValue
from ...config import parse_option_value
from ...model import NodeRef
from ...runner import EncodeRun, EncodeSpec, Status
from ...workerio import WorkerError, find_output, format_command, probe
from ..helpers import Context, Printer, resolve_python, script_args


def _encoder_options(items: list[str] | None) -> dict[str, OptionValue]:
    """Parse `--opt key=value` items. A bare `key` is a flag."""
    result: dict[str, OptionValue] = {}
    for item in items or ():
        key, sep, value = item.partition("=")
        if not key:
            raise ValueError(f"--opt expects key or key=value, got {item!r}")
        result[key] = parse_option_value(value) if sep else True
    return result


def encode(
    script: Path,
    /,
    *encoder_args: str,
    node: NodeRef,
    encoder: str,
    output: Annotated[Path, Parameter(name=["--output", "-o"])],
    binary: str | None = None,
    python: Path | None = None,
    arg: list[str] | None = None,
    opt: list[str] | None = None,
) -> int:
    """
    Encode one output of a script directly (test command).

    ```bash
    kaze encode ep01.vpy --node 0 --encoder x265 -o ep01.hevc --opt crf=16
    kaze encode ep01.vpy --node 0 --encoder x265 -o ep01.hevc -- --crf 16
    ```

    Args:
        script: VapourSynth script.
        encoder_args: Arguments passed to the encoder unchanged. Put them after "--".
        node: Output node index. "first" and "last" pick among the outputs of the kind the encoder needs.
        encoder: Encoder name, for example x265.
        output: Encoded file.
        binary: Encoder executable. By default, found in PATH.
        python: Interpreter to use. By default, a venv next to the script.
        arg: Script argument as key=value. Repeat for more arguments.
        opt: Encoder option as key=value, or key alone for a flag. Repeat for more options.
    """
    adapter = ADAPTERS.get(encoder)
    if adapter is None:
        raise ValueError(f"Unknown encoder {encoder!r}. Choose one of: {', '.join(sorted(ADAPTERS))}")
    options = _encoder_options(opt)
    args = script_args(arg)
    ctx = Context.get()
    found = ctx.settings.resolve_binary(adapter.name, adapter.default_binary, binary)
    if found is None:
        where = binary or ctx.settings.tools.get(adapter.name) or f"{adapter.default_binary} in PATH"
        raise WorkerError(f"{adapter.name} was not found ({where}). Pass --binary.")

    script_python = resolve_python(script, python)
    outputs, _logs = asyncio.run(probe(script_python, ctx.worker, script, args))
    output_node = find_output(outputs, node, video=adapter.is_video)

    frames = output_node["num_frames"]
    command = adapter.build_args(found, output, output_node, options=options, extra_args=list(encoder_args))
    print(f"Encoder command: {format_command(command)}", file=sys.stderr)
    spec = EncodeSpec(
        python=script_python,
        worker=ctx.worker,
        script=script,
        node=output_node["index"],
        adapter=adapter,
        encoder_command=command,
        expected_frames=frames,
        script_args=args,
    )
    printer = Printer()
    result = asyncio.run(EncodeRun(spec, lambda event: printer.run_event("", event)).run())
    printer.finish()
    print(
        f"{result.status}: {result.frames_written}/{result.expected_frames} frames in {result.seconds:.2f}s "
        f"(worker exit {result.worker_exit}, encoder exit {result.encoder_exit})",
        file=sys.stderr,
    )
    if result.reason:
        print(result.reason, file=sys.stderr)
    return 0 if result.status is Status.DONE else 1

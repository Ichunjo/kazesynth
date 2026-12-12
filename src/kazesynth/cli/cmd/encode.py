from pathlib import Path
from typing import Annotated

from cyclopts import Parameter
from rich.text import Text

from ...adapters import ADAPTERS, OptionValue
from ...config.encoder import parse_option_value
from ...core.model import NodeRef
from ...ipc.live import LOADING_SCRIPT
from ...run.runner import EncodeRun, EncodeSpec, Status
from ...run.workerio import WorkerError, find_output, format_command, probe
from ..console import STATE_STYLES, err, styled_state
from ..helpers import Context, Printer, resolve_python, script_args


async def encode(
    script: Path,
    /,
    *encoder_args: str,
    node: Annotated[NodeRef, Parameter(metavar="INDEX|first|last", show_choices=False)],
    encoder: Annotated[str, Parameter(metavar="NAME")],
    output: Annotated[Path, Parameter(name=["--output", "-o"])],
    binary: Annotated[str | None, Parameter(metavar="PATH")] = None,
    python: Path | None = None,
    arg: Annotated[list[str] | None, Parameter(metavar="KEY=VALUE")] = None,
    opt: Annotated[list[str] | None, Parameter(metavar="KEY[=VALUE]")] = None,
) -> int:
    """
    Encode one output of a script directly, without a job.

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
    if (adapter := ADAPTERS.get(encoder)) is None:
        raise ValueError(f"Unknown encoder {encoder!r}. Choose one of: {', '.join(sorted(ADAPTERS))}")

    options = _encoder_options(opt)
    args = script_args(arg)
    ctx = Context.get()

    found = ctx.settings.resolve_binary(adapter.name, adapter.default_binary, binary)
    if found is None:
        where = binary or ctx.settings.tools.get(adapter.name) or f"{adapter.default_binary} in PATH"
        raise WorkerError(f"{adapter.name} was not found ({where}). Pass --binary.")

    script_python = resolve_python(script, python)
    with Printer() as p:
        p.starting("", LOADING_SCRIPT)
        outputs, _logs = await probe(script_python, ctx.worker, script, args)
        output_node = find_output(outputs, node, video=adapter.is_video)

        frames = output_node["num_frames"]
        command = adapter.build_args(found, output, output_node, options=options, extra_args=encoder_args)
        p.line(f"Encoder command: {format_command(command)}")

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
        p.starting("")
        result = await EncodeRun(spec, lambda event: p.run_event("", event)).run()

    err.print(
        Text.assemble(
            styled_state(result.status),
            f": {result.frames_written}/{result.expected_frames} frames in {result.seconds:.2f}s "
            f"(worker exit {result.worker_exit}, encoder exit {result.encoder_exit})",
        )
    )
    if result.reason:
        err.print(Text(result.reason, STATE_STYLES[result.status]))

    return 0 if result.status is Status.DONE else 1


def _encoder_options(items: list[str] | None) -> dict[str, OptionValue]:
    result: dict[str, OptionValue] = {}
    for item in items or ():
        key, sep, value = item.partition("=")
        if not key:
            raise ValueError(f"--opt expects key or key=value, got {item!r}")
        result[key] = parse_option_value(value) if sep else True
    return result

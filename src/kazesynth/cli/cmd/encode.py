from pathlib import Path
from typing import Annotated

from cyclopts import Parameter
from rich.text import Text

from ...adapters import ADAPTERS, OptionValue
from ...config import ProjectConfig, parse_option_value
from ...core import ConfigError, EncoderSettings, NodeRef, WorkerError
from ...ipc import LOADING_SCRIPT
from ...run import EncodeRun, EncodeSpec, Status, find_output, format_command, probe
from ..console import STATE_STYLES, err, styled_state
from ..helpers import Context, Printer, resolve_python, script_args


async def encode(
    script: Path,
    /,
    *encoder_args: str,
    node: Annotated[NodeRef, Parameter(metavar="INDEX|first|last", show_choices=False)],
    output: Annotated[Path, Parameter(name=["--output", "-o"])],
    encoder: Annotated[str | None, Parameter(metavar="NAME", choices=sorted(ADAPTERS))] = None,
    preset: Annotated[str | None, Parameter(metavar="NAME")] = None,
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
    kaze encode ep01.vpy --node 0 --preset x265-slow -o ep01.hevc
    ```

    Args:
        script: VapourSynth script.
        encoder_args: Arguments passed to the encoder unchanged. Put them after "--".
        node: Output node index. "first" and "last" pick among the outputs of the kind the encoder needs.
        output: Encoded file.
        encoder: Encoder name. By default, the tool of the preset.
        preset: A saved preset, global or of the project of the current folder.
        binary: Encoder executable. By default, the preset's, then found in PATH.
        python: Interpreter to use. By default, a venv next to the script.
        arg: Script argument as key=value. Repeat for more arguments.
        opt: Encoder option as key=value, or key alone for a flag. Replaces the same preset option.
    """
    ctx = Context.get()
    base = _find_preset(ctx.presets, preset) if preset is not None else None
    tool = encoder if encoder is not None else base.tool if base is not None else None

    if tool is None:
        raise ConfigError("pass --encoder or --preset")
    if base is not None and encoder is not None and base.tool != encoder:
        raise ConfigError(f"preset {preset!r} uses {base.tool}, not {encoder}")

    settings = base if base is not None else EncoderSettings(tool)
    adapter, settings = (
        ADAPTERS[tool],
        settings._replace(
            options={**settings.options, **_encoder_options(opt)},
            extra_args=(*settings.extra_args, *encoder_args),
        ),
    )
    args = script_args(arg)

    explicit = binary or settings.binary
    found = ctx.settings.resolve_binary(adapter.name, adapter.default_binary, explicit)
    if found is None:
        where = explicit or ctx.settings.tools.get(adapter.name) or f"{adapter.default_binary} in PATH"
        raise WorkerError(f"{adapter.name} was not found ({where}). Pass --binary.")

    script_python = resolve_python(script, python)
    with Printer() as p:
        p.starting("", LOADING_SCRIPT)
        outputs, _logs = await probe(script_python, ctx.worker, script, args)
        output_node = find_output(outputs, node, video=adapter.is_video)

        frames = output_node["num_frames"]
        cmd = adapter.build_args(found, output, output_node, options=settings.options, extra_args=settings.extra_args)
        p.line(f"Encoder command: {format_command(cmd)}")

        spec = EncodeSpec(
            python=script_python,
            worker=ctx.worker,
            script=script,
            node=output_node["index"],
            adapter=adapter,
            encoder_command=cmd,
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


def _find_preset(presets: dict[str, EncoderSettings], name: str) -> EncoderSettings:
    if (project := ProjectConfig.find(Path.cwd(), presets)) is not None:
        presets = {**presets, **project.presets}

    if name not in presets:
        known = ", ".join(sorted(presets)) or "none"
        raise ConfigError(f"unknown preset {name!r} (known presets: {known})")

    return presets[name]

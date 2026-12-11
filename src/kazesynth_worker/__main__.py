"""Worker entry point: ``python worker.pyz env|probe|render ...``."""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from pathlib import Path
from typing import NoReturn, override

from . import streams
from .exception import UsageError
from .protocol import PROTOCOL_VERSION, ErrorEvent, EventType, ExitCode, HelloEvent, OutputFormat


class CustomArgumentParser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def parser() -> argparse.ArgumentParser:
    parser = CustomArgumentParser(prog="kaze-worker")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("env", help="report Python and VapourSynth versions")

    for name in ("probe", "render"):
        sub = commands.add_parser(name)
        sub.add_argument("script", type=Path)
        sub.add_argument("--arg", dest="args", action="append", type=_parse_script_arg, default=[])

        if name == "render":
            sub.add_argument("--node", type=int, required=True)
            sub.add_argument("--format", type=OutputFormat, choices=list(OutputFormat), required=True)
            sub.add_argument("--supervised", action="store_true", help="exit when stdin closes")
            sub.add_argument("--start", type=int, default=0, help="first frame to write (video only)")
            sub.add_argument("--end", type=int, default=None, help="frame after the last one to write (video only)")

    return parser


def main(argv: list[str] | None = None) -> int:
    # Before VapourSynth is imported and creates the core, so plugins see the new handles.
    frames_out = streams.install()
    streams.emit(HelloEvent(type=EventType.HELLO, protocol=PROTOCOL_VERSION, pid=os.getpid()))

    try:
        ns = parser().parse_args(argv)
    except UsageError as error:
        streams.emit(ErrorEvent(type=EventType.ERROR, kind="usage", message=str(error)))
        return ExitCode.USAGE

    try:
        from . import commands
    except ImportError:
        streams.emit(ErrorEvent(type=EventType.ERROR, kind="environment", message=traceback.format_exc()))
        return ExitCode.SCRIPT_ERROR

    try:
        code = commands.main(ns, frames_out)
    except Exception:  # ruff: ignore[catch-exception-or-base-exception]
        streams.emit(ErrorEvent(type=EventType.ERROR, kind="unexpected", message=traceback.format_exc()))
        code = ExitCode.UNEXPECTED

    frames_out.close()
    return code


def _parse_script_arg(text: str) -> tuple[str, str]:
    key, sep, value = text.partition("=")

    if not sep or not key:
        raise argparse.ArgumentTypeError(f"expected key=value, got {text!r}")

    return key, value


if __name__ == "__main__":
    sys.exit(main())

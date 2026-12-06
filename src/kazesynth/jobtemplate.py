"""
Job templates: job files with ``{name}`` placeholders, in the ``[jobs]`` table of a project file.
"""

import glob
import re
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path, PurePath

from .adapters import Adapter
from .config import ProjectConfig, Table
from .exception import ConfigError
from .jobfile import parse_job
from .model import EncoderSettings, JobSpec

_PLACEHOLDER = re.compile(r"\{\{|\}\}|\{(\w+)\}")
"""``{name}`` is a placeholder. ``{{`` and ``}}`` are literal braces."""
_RANGE = re.compile(r"(\d+)\.\.(\d+)")
_KEY = re.compile(r"\w+")


def parse_values(text: str) -> list[str]:
    """
    Read values like ``01..03,07``.

    A range keeps the width of its start: ``01..03`` gives ``01 02 03``, and ``1..3`` gives ``1 2 3``.
    """
    values: list[str] = []
    for raw in text.split(","):
        part = raw.strip()
        if not part:
            raise ConfigError(f"empty value in {text!r}")
        if ".." not in part:
            values.append(part)
            continue

        match = _RANGE.fullmatch(part)
        if match is None:
            raise ConfigError(f"{part!r}: a range is two whole numbers, like 01..12")

        start, end = match.groups()
        if int(start) > int(end):
            raise ConfigError(f"{part!r}: the start of a range must not be after its end")

        values.extend(str(number).zfill(len(start)) for number in range(int(start), int(end) + 1))
    return values


def parse_assignments(items: Sequence[str]) -> dict[str, list[str]]:
    """Read ``key=values`` items, like ``ep=01..12``."""
    result: dict[str, list[str]] = {}
    for item in items:
        key, sep, text = item.partition("=")
        if not sep or not _KEY.fullmatch(key):
            raise ConfigError(f"expected key=values, like ep=01..12, got {item!r}")

        if key in result:
            raise ConfigError(f"{key} is given twice")

        result[key] = parse_values(text)
    return result


def placeholders(template: Table) -> set[str]:
    """The placeholder names that the template uses."""
    return set(_names(_data(template)))


def template_queue(template: Table) -> str | None:
    """The queue that the template sets for its jobs, if any."""
    return template.string_or_none("queue")


def find_values(template: Table, base_dir: Path) -> list[dict[str, str]]:
    """
    Find the values from the files that match ``script``, in natural order (``2`` before ``10``).

    A placeholder matches any text inside one folder or file name.
    A relative ``script`` starts at ``base_dir``.
    """
    script = template.string("script")
    if not (names := set(_names(script))):
        raise ConfigError(f"{template.where}: `script` has no placeholder, so give the values, like ep=01..12")

    if others := (placeholders(template) - names):
        raise ConfigError(
            f"{template.where}: give values for {', '.join(sorted(others))}. "
            "Only the placeholders of `script` can be found from files"
        )

    anchor = PurePath(script).anchor
    root = Path(anchor) if anchor else base_dir
    pattern, regex = _file_pattern(script[len(anchor) :])

    found: list[tuple[str, dict[str, str]]] = []
    for path in root.glob(pattern, case_sensitive=True):
        text = path.relative_to(root).as_posix()
        match = regex.fullmatch(text)
        if match is not None and path.is_file():
            found.append((text, match.groupdict()))

    if not found:
        raise ConfigError(f"{template.where}: no file matches {pattern!r} in {root}")

    found.sort(key=lambda item: (_natural_key(item[0]), item[0]))
    return [values for _text, values in found]


def expand(
    project: ProjectConfig,
    name: str,
    assignments: Mapping[str, Sequence[str]],
    global_presets: Mapping[str, EncoderSettings],
    adapters: Mapping[str, Adapter],
) -> list[JobSpec]:
    """
    Make the jobs of one template of ``project``.

    Without ``assignments``, the values are found from files (see ``find_values``).
    Only one key may have several values, and there is one job for each of them.
    The other keys give their one value to every job.
    Relative paths start at the folder of the project file.
    """
    template = project.jobs.get(name)
    if template is None:
        known = ", ".join(sorted(project.jobs)) or "none"
        raise ConfigError(f"{project.path}: no job template {name!r} (known: {known})")

    base_dir = project.path.parent
    rows: list[dict[str, str]]
    if assignments:
        rows = _rows(template, assignments)
    elif placeholders(template):
        rows = find_values(template, base_dir)
    else:
        rows = [{}]

    presets = {**global_presets, **project.presets}
    data = {key: value for key, value in _data(template).items() if key != "queue"}
    specs: list[JobSpec] = []
    for row in rows:
        where = f"{template.where} ({', '.join(f'{key}={value}' for key, value in row.items())})"
        table = Table({key: _substitute(value, row) for key, value in data.items()}, where)
        default_name = "_".join([name, *row.values()])
        specs.append(parse_job(table, base_dir=base_dir, default_name=default_name, presets=presets, adapters=adapters))
    return specs


def _rows(template: Table, assignments: Mapping[str, Sequence[str]]) -> list[dict[str, str]]:
    """Turn ``key=values`` into one dict of values for each job."""

    used = placeholders(template)
    unused = sorted(set(assignments) - used)
    if unused:
        raise ConfigError(f"{template.where}: the template has no placeholder {', '.join(unused)}")

    missing = sorted(used - set(assignments))
    if missing:
        raise ConfigError(f"{template.where}: give values for {', '.join(missing)}, like {missing[0]}=01..12")

    several = [key for key, values in assignments.items() if len(values) > 1]
    if len(several) > 1:
        raise ConfigError(f"{' and '.join(several)} have several values, but only one key can")

    count = max(len(values) for values in assignments.values())
    return [
        {key: values[index] if len(values) > 1 else values[0] for key, values in assignments.items()}
        for index in range(count)
    ]


def _data(template: Table) -> dict[str, object]:
    return {key: template.raw(key) for key in template.names()}


def _names(value: object) -> Iterator[str]:
    """The placeholder names in the strings of a TOML value."""
    match value:
        case str():
            for match in _PLACEHOLDER.finditer(value):
                if match.group(1) is not None:
                    yield match.group(1)
        case list():
            for item in value:
                yield from _names(item)
        case dict():
            for item in value.values():
                yield from _names(item)


def _substitute(value: object, row: Mapping[str, str]) -> object:
    """Replace the placeholders in the strings of a TOML value. Keys, numbers and booleans stay the same."""
    if isinstance(value, str):
        return _PLACEHOLDER.sub(lambda match: row[match.group(1)] if match.group(1) else match.group(0)[0], value)
    if isinstance(value, list):
        return [_substitute(item, row) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, row) for key, item in value.items()}
    return value


def _file_pattern(script: str) -> tuple[str, re.Pattern[str]]:
    """
    Turn a relative ``script`` with placeholders into a glob pattern, and a regex that reads the values.

    A placeholder that comes again must have the same value.
    """
    pattern = ""
    regex = ""
    seen: set[str] = set()
    position = 0

    for match in _PLACEHOLDER.finditer(script):
        literal = script[position : match.start()]
        pattern += glob.escape(literal)
        regex += re.escape(literal)
        position = match.end()
        name = match.group(1)

        if name is None:
            pattern += match.group(0)[0]
            regex += re.escape(match.group(0)[0])
        elif name in seen:
            pattern += "*"
            regex += f"(?P={name})"
        else:
            seen.add(name)
            pattern += "*"
            regex += rf"(?P<{name}>[^/\\]+)"

    literal = script[position:]
    pattern += glob.escape(literal)
    regex += re.escape(literal)
    return pattern, re.compile(regex)


def _natural_key(text: str) -> tuple[str | int, ...]:
    """Split the digits from the text, so ``2`` sorts before ``10``. Digits are at odd positions."""
    return tuple(int(part) if index % 2 else part for index, part in enumerate(re.split(r"(\d+)", text)))

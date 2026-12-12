from pathlib import Path

from ...config.jobfile import TEMPLATE
from ...config.project import PROJECT_FILE, PROJECT_TEMPLATE, PYPROJECT_FILE


def template(file: Path, /, *, force: bool = False) -> int:
    """
    Write a job file or a project file to start from.

    The file has comments that explain every field.
    A file named kaze.toml gets the project template: presets and job templates.
    Any other name gets the job file template.
    Edit the file, then add the jobs with `kaze add` or `kaze run`.

    ```bash
    kaze template ep01.toml  # a job file
    kaze template kaze.toml  # a project file
    ```

    Args:
        file: File (TOML) to write.
        force: Replace the file if it exists.
    """
    if file.name == PYPROJECT_FILE:
        raise ValueError(
            f"Kazé does not write {PYPROJECT_FILE}. "
            f"Run `kaze template {PROJECT_FILE}`, then copy its tables under [tool.kaze]."
        )
    if file.exists() and not force:
        raise ValueError(f"{file} already exists. Use --force to replace it.")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(PROJECT_TEMPLATE if file.name == PROJECT_FILE else TEMPLATE, encoding="utf-8")
    print(f"template written to {file}")
    return 0

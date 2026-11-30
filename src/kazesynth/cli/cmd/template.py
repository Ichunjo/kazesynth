from pathlib import Path

from ...jobfile import TEMPLATE


def template(file: Path, /, *, force: bool = False) -> int:
    """
    Write a job file template with comments.

    Edit the file, then add it with `kaze add` or `kaze run`.

    ```bash
    kaze template ep01.toml
    ```

    Args:
        file: Job file (TOML) to write.
        force: Replace the file if it exists.
    """
    if file.exists() and not force:
        raise ValueError(f"{file} already exists. Use --force to replace it.")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(TEMPLATE, encoding="utf-8")
    print(f"template written to {file}")
    return 0

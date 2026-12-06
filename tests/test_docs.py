"""Check that the configuration pages of the docs list every key that Kazé reads."""

from pathlib import Path

import pytest

from kazesynth.config import PRESET_KEYS, SETTINGS_KEYS
from kazesynth.jobfile import JOB_KEYS, MUX_INPUT_KEYS, MUX_KEYS, TRACK_KEYS

CONFIG_DOCS = Path(__file__).parent.parent / "docs" / "configuration"


@pytest.mark.parametrize(
    ("page", "keys"),
    [
        ("job-files.md", JOB_KEYS | TRACK_KEYS | MUX_KEYS | MUX_INPUT_KEYS),
        ("presets.md", PRESET_KEYS),
        ("projects.md", {"queue"}),
        ("settings.md", SETTINGS_KEYS),
    ],
)
def test_config_page_lists_every_key(page: str, keys: set[str]) -> None:
    # A new key must go in its page.
    text = (CONFIG_DOCS / page).read_text(encoding="utf-8")
    assert {key for key in keys if f"`{key}`" not in text} == set()

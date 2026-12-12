"""
Helpers for the app tests.

``make_app`` runs the process that runs jobs in the test's event loop: UI tests never start a real one.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from textual.pilot import Pilot
from textual.widgets import OptionList, Static

from kazesynth.config import Settings
from kazesynth.core import EncoderSettings, JobSpec, Paths, TrackSpec
from kazesynth.ipc import serve_jobs
from kazesynth.store import Store
from kazesynth.ui.app import KazeApp
from kazesynth.ui.dialogs import ChoiceDialog, ConfirmDialog

from ..helpers import FAKES, PATTERNS

SIZE = (140, 45)  # the default terminal size for the app tests

HOSTS: list[asyncio.Task[None]] = []
"""
Processes that run jobs, started by the apps of the current test.
The ``stop_hosts`` fixture stops them.
"""


class _Running:
    def poll(self) -> int | None:
        return None


def make_app(
    paths: Paths,
    worker: Path,
    settings: Settings | None = None,
    project_dir: Path | None = None,
) -> KazeApp:
    """An app whose "background process" runs in the test's event loop, with the fake encoders."""
    config = settings or Settings()
    store = Store(paths.database, FAKES)
    presets = {"fv": EncoderSettings("fake-video"), "fa": EncoderSettings("fake-audio")}

    def start_host(paths: Paths) -> _Running:
        host = serve_jobs(paths, config, worker, background=True, grace=60, adapters=FAKES)
        HOSTS.append(asyncio.create_task(host))
        return _Running()

    return KazeApp(paths, config, presets, store, worker, adapters=FAKES, start=start_host, project_dir=project_dir)


def slow_patterns_spec(vs_python: Path, out: Path) -> JobSpec:
    """One video track of the patterns script, slow enough to still be running during the test."""
    return JobSpec(
        name="slow",
        script=PATTERNS,
        python=vs_python,
        script_args={"frames": "400", "width": "320", "height": "240"},
        tracks=(
            TrackSpec(
                node=0,
                encoder=EncoderSettings("fake-video", options={"chunk-delay": 0.05}),
                output=out,
            ),
        ),
    )


def notifications(app: KazeApp, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect the messages that ``app.notify`` would show."""
    messages: list[str] = []

    def notify(message: str, **_: object) -> None:
        messages.append(message)

    monkeypatch.setattr(app, "notify", notify)
    return messages


async def wait_for(pilot: Pilot[None], condition: Callable[[], bool], seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        await pilot.pause(0.05)


async def choose(pilot: Pilot[None], app: KazeApp, key: str) -> None:
    """Pick ``key`` in the open ChoiceDialog."""
    await wait_for(pilot, lambda: isinstance(app.screen, ChoiceDialog))
    choices = app.screen.query_one("#choices", OptionList)
    choices.highlighted = choices.get_option_index(key)
    choices.action_select()


async def confirm(pilot: Pilot[None], app: KazeApp) -> str:
    """
    Click OK in the ConfirmDialog and return its message.
    The buttons are mounted after the dialog and its text, so wait until OK has a place on the screen.
    """
    await wait_for(
        pilot,
        lambda: (
            isinstance(app.screen, ConfirmDialog)
            and bool(app.screen.query("#ok"))
            and bool(app.screen.query_one("#ok").region)
        ),
    )
    message = str(app.screen.query_one(".dialog-text", Static).render())
    assert await pilot.click("#ok"), "the click lands on OK"
    return message


async def connected(pilot: Pilot[None], app: KazeApp) -> None:
    """Wait until the app is connected to the process that runs jobs."""
    await wait_for(pilot, lambda: app.scheduler.info is not None)


async def header_ready(pilot: Pilot[None], app: KazeApp) -> None:
    """
    Wait until the header of the top screen has set its title.

    When ``Header`` mounts, it queues title updates on the app and on the screen (``call_next``).
    If the app stops before they run, Textual raises ``NoMatches``, because it only ignores ``NoScreen``.
    So a test that ends just after a new screen opens waits for this first.
    """

    def title_shown() -> bool:
        titles = app.screen.query("HeaderTitle")
        return bool(titles) and app.title in str(titles.first(Static).content)

    # A shown title means the header has mounted and queued all its updates.
    await wait_for(pilot, title_shown)
    # Each queue runs in order, so the updates have run once these markers have.
    done: set[str] = set()
    app.call_next(done.add, "app")
    app.screen.call_next(done.add, "screen")
    await wait_for(pilot, lambda: len(done) == 2)


def footer_keys(app: KazeApp) -> list[str]:
    """The keys in the footer of the top screen, as shown: ``["n New", "c Cancel", ...]``."""
    return [str(key.render()).strip() for key in app.screen.query("Footer FooterKey, Footer FooterLabel")]

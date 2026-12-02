"""Fixtures for the app tests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import pytest

from .helpers import HOSTS


@pytest.fixture(autouse=True)
async def stop_hosts() -> AsyncGenerator[None]:
    """After the test, stop the processes that its apps started to run jobs."""
    yield
    for task in HOSTS:
        task.cancel()
    await asyncio.gather(*HOSTS, return_exceptions=True)
    HOSTS.clear()

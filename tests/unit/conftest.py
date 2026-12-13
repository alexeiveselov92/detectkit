"""Shared unit-test fixtures."""

from __future__ import annotations

from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _fresh_events_cache() -> Iterator[None]:
    """Each test starts without a cached anomaly-events scan (``control.queries``)."""
    from detectkit.control.queries import clear_events_cache

    clear_events_cache()
    yield
    clear_events_cache()

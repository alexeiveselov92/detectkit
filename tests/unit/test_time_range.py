"""The shared window grammar (RFC 0004 phase 2b): presets, durations, explicit ranges."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from detectkit.control.time_range import WindowError, is_window, parse_window

NOW = datetime(2026, 12, 11, 12, 0)


@pytest.mark.parametrize(
    ("text", "back"),
    [
        ("24h", timedelta(hours=24)),
        ("7d", timedelta(days=7)),
        ("30d", timedelta(days=30)),
        ("90d", timedelta(days=90)),
        ("6h", timedelta(hours=6)),
        ("90min", timedelta(minutes=90)),
        ("2w", timedelta(weeks=2)),
    ],
)
def test_a_duration_ends_now(text: str, back: timedelta) -> None:
    w = parse_window(text, NOW)
    assert (w.start, w.end) == (NOW - back, None)
    assert w.is_live and not w.is_all


def test_all_is_unbounded() -> None:
    w = parse_window("all", NOW)
    assert w.is_all and w.start is None and w.end is None


def test_an_explicit_range_keeps_both_ends() -> None:
    w = parse_window("2026-12-04T15:00..2026-12-05T09:00", NOW)
    assert w.start == datetime(2026, 12, 4, 15, 0)
    assert w.end == datetime(2026, 12, 5, 9, 0)
    assert not w.is_live


def test_a_range_to_now_is_live_and_dates_alone_work() -> None:
    w = parse_window("2026-12-04..now", NOW)
    assert w.start == datetime(2026, 12, 4) and w.end is None and w.is_live


def test_an_offset_is_converted_to_naive_utc() -> None:
    w = parse_window("2026-12-04T15:00:00+03:00..2026-12-04T18:00:00Z", NOW)
    assert w.start == datetime(2026, 12, 4, 12, 0)
    assert w.end == datetime(2026, 12, 4, 18, 0)


@pytest.mark.parametrize(
    "text",
    ["", "7", "7days", "0h", "-1d", "2026-12-05..2026-12-04", "x..now", "2026-12-04..y", "99999w"],
)
def test_anything_else_is_refused_with_the_accepted_forms(text: str) -> None:
    with pytest.raises(WindowError):
        parse_window(text, NOW)
    assert not is_window(text, NOW)


def test_the_error_names_the_forms() -> None:
    with pytest.raises(WindowError, match="duration like 24h"):
        parse_window("last week", NOW)

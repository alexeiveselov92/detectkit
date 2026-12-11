"""The time range every windowed read takes (RFC 0004 phase 2b).

One grammar, shared by the overview rows, the anomaly events, the alert groups and
the report, on every door (``dtk ui``, ``dtk mcp``, ``/api/v1``):

- ``all`` — everything, bounded per metric by the caller;
- a duration back from now: ``<n>min`` / ``<n>h`` / ``<n>d`` / ``<n>w``
  (the old presets ``24h`` / ``7d`` / ``30d`` / ``90d`` are just durations);
- an explicit range ``<from>..<to>``: ISO dates or date-times in UTC
  (``2026-12-04``, ``2026-12-04T15:00``, ``2026-12-04T15:00:00Z``); ``<to>`` may be
  ``now``, which keeps the range live.

``end`` is ``None`` while the range ends now, so the caller resolves it the way it
always has (the metric's newest point). Pure: no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

_UNIT_SECONDS = {"min": 60, "h": 3600, "d": 86400, "w": 7 * 86400}
_DURATION = re.compile(r"^(\d{1,6})(min|h|d|w)$")
# a range no longer than this many days is refused past it (a typo'd year, not a range)
MAX_RANGE_DAYS = 3660


class WindowError(ValueError):
    """The text is not a time range this grammar takes."""


@dataclass(frozen=True)
class TimeWindow:
    """A parsed time range; ``start``/``end`` are naive UTC, ``None`` = unbounded/now."""

    text: str
    start: datetime | None
    end: datetime | None

    @property
    def is_all(self) -> bool:
        return self.start is None and self.end is None

    @property
    def is_live(self) -> bool:
        """Whether the range ends now (new data keeps landing in it)."""
        return self.end is None


def _parse_instant(text: str) -> datetime:
    raw = text.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        value = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise WindowError(f"not a date or date-time: {text!r}") from exc
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def parse_window(text: str, now: datetime) -> TimeWindow:
    """Parse *text* into a :class:`TimeWindow` relative to *now* (naive UTC).

    Raises :class:`WindowError` (a ``ValueError``) with a message that names the
    accepted forms.
    """
    raw = (text or "").strip()
    if raw == "all":
        return TimeWindow(raw, None, None)
    m = _DURATION.match(raw)
    if m:
        seconds = int(m.group(1)) * _UNIT_SECONDS[m.group(2)]
        if seconds <= 0:
            raise WindowError(f"window {text!r} must be longer than zero")
        if seconds > MAX_RANGE_DAYS * 86400:
            raise WindowError(f"window {text!r} is longer than {MAX_RANGE_DAYS} days")
        return TimeWindow(raw, now - timedelta(seconds=seconds), None)
    if ".." in raw:
        left, right = raw.split("..", 1)
        start = _parse_instant(left)
        end = None if right.strip() == "now" else _parse_instant(right)
        stop = end if end is not None else now
        if stop <= start:
            raise WindowError(f"window {text!r} ends before it starts")
        if stop - start > timedelta(days=MAX_RANGE_DAYS):
            raise WindowError(f"window {text!r} is longer than {MAX_RANGE_DAYS} days")
        return TimeWindow(raw, start, end)
    raise WindowError(
        f"Unknown window {text!r}. Use all, a duration like 24h, 7d, 2w or 90min, "
        "or a range like 2026-12-04T15:00..2026-12-05T09:00 (the end may be 'now')."
    )


def is_window(text: str, now: datetime) -> bool:
    try:
        parse_window(text, now)
    except WindowError:
        return False
    return True

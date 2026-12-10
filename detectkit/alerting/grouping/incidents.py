"""Incident state across runs (RFC 0002 phase 4b).

With ``correlation.alert_grouping`` set, the grouped alerts of one lineage family on
one channel are followed across ``dtk run`` invocations as an **incident** in
``_dtk_incident_state``:

- the first grouped message opens it (the 4a message, unchanged);
- a later run's alerts of that family **join** it with one follow-up message — while
  it is open, or up to ``window`` after it resolved (then it reopens);
- member recoveries fold silently; when every member has recovered, **one** incident
  recovery goes out (if the lead's block set ``notify_on_recovery``);
- an incident idle for ``max_open`` closes as ``expired`` without a message, the
  next time its family flushes.

The flush of one family runs under a ``_dtk_tasks`` lock (``incident:<family>``), so
two concurrent runs can't both open an incident for it.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from detectkit.utils.datetime_utils import now_utc_naive

LOCK_PREFIX = "incident:"
LOCK_PROCESS = "alert_grouping"


def lock_key(family: str) -> str:
    return f"{LOCK_PREFIX}{family}"


def format_duration(seconds: float) -> str:
    """``2h 10m`` / ``40m`` / ``3d 4h`` (minute resolution, at least ``1m``)."""
    minutes = max(1, int(round(seconds / 60)))
    days, rem = divmod(minutes, 24 * 60)
    hours, mins = divmod(rem, 60)
    parts = [f"{days}d"] if days else []
    if hours:
        parts.append(f"{hours}h")
    if mins and not days:
        parts.append(f"{mins}m")
    return " ".join(parts) or "1m"


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


class IncidentTracker:
    """Reads and writes ``_dtk_incident_state`` for the alert-grouping flush."""

    def __init__(
        self,
        internal: Any,
        *,
        window_seconds: int,
        max_open_seconds: int,
        now: Callable[[], datetime] = now_utc_naive,
        lock_wait_seconds: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.internal = internal
        self.window = timedelta(seconds=window_seconds)
        self.max_open = timedelta(seconds=max_open_seconds)
        self._now = now
        self._lock_wait = lock_wait_seconds
        self._sleep = sleep
        self.events: list[dict[str, Any]] = []

    def now(self) -> datetime:
        return self._now()

    # ── locking ──────────────────────────────────────────────────────────

    @contextmanager
    def lock(self, family: str, echo: Callable[[str], None] = print) -> Iterator[None]:
        """Hold the family lock; after ``lock_wait_seconds`` go on without it."""
        key = lock_key(family)
        held = False
        deadline = time.monotonic() + self._lock_wait
        while True:
            try:
                held = bool(self.internal.acquire_lock(key, key, LOCK_PROCESS, timeout_seconds=300))
            except Exception as exc:  # a lock failure must not drop the alerts
                echo(f"│ ⚠ incident lock for {family} unavailable: {exc}")
                break
            if held or time.monotonic() >= deadline:
                break
            self._sleep(0.5)
        if not held:
            echo(f"│ ⚠ incident lock for {family} is held elsewhere; flushing without it")
        try:
            yield
        finally:
            if held:
                try:
                    self.internal.release_lock(key, key, LOCK_PROCESS, "completed")
                except Exception as exc:
                    echo(f"│ ⚠ could not release the incident lock for {family}: {exc}")

    # ── state ────────────────────────────────────────────────────────────

    def current(self, family: str, channel: str) -> dict[str, Any] | None:
        """The family's live incident on *channel*: open, or resolved within ``window``.

        An open incident idle for ``max_open`` is written ``expired`` here (lazy
        expiry, no message) and is not live.
        """
        inc = self.internal.latest_incident(family, channel)
        if inc is None:
            return None
        now = self.now()
        if inc["status"] == "open":
            if now - inc["last_activity_at"] >= self.max_open:
                inc.update(status="expired", closed_at=now)
                self.internal.save_incident(inc)
                self._event("expired", inc, list(inc["members"]))
                return None
            return inc
        if inc["status"] == "resolved" and inc.get("closed_at") is not None:
            if now - inc["closed_at"] < self.window:
                return inc
        return None

    def open(
        self, family: str, channel: str, lead: str, members: dict[str, bool]
    ) -> dict[str, Any]:
        """Open a new incident led by *lead*; *members* maps metric → notify_on_recovery."""
        now = self.now()
        inc: dict[str, Any] = {
            "incident_id": secrets.token_hex(8),
            "family": family,
            "channel": channel,
            "lead_metric": lead,
            "status": "open",
            "opened_at": now,
            "last_activity_at": now,
            "closed_at": None,
            "members": {},
        }
        self._add_alerts(inc, members, now)
        self.internal.save_incident(inc)
        self._event("opened", inc, list(members))
        return inc

    def join(self, inc: dict[str, Any], members: dict[str, bool]) -> None:
        """New alerts join *inc* (reopening it when it had resolved)."""
        now = self.now()
        self._add_alerts(inc, members, now)
        inc.update(status="open", closed_at=None, last_activity_at=now)
        self.internal.save_incident(inc)
        self._event("follow_up", inc, list(members))

    def recover(self, inc: dict[str, Any], metrics: list[str]) -> bool:
        """Mark *metrics* recovered in memory; ``True`` when every member has."""
        now = self.now()
        for name in metrics:
            if name in inc["members"]:
                inc["members"][name]["recovered_at"] = _iso(now)
        inc["last_activity_at"] = now
        return all(m.get("recovered_at") for m in inc["members"].values())

    def save_member_recoveries(self, inc: dict[str, Any], metrics: list[str]) -> None:
        self.internal.save_incident(inc)
        self._event("member_recovered", inc, metrics)

    def resolve(self, inc: dict[str, Any], metrics: list[str]) -> None:
        inc.update(status="resolved", closed_at=self.now())
        self.internal.save_incident(inc)
        self._event("resolved", inc, metrics)

    # ── messages ─────────────────────────────────────────────────────────

    def follow_up_note(self, inc: dict[str, Any]) -> str:
        opened = f"{inc['opened_at']:%Y-%m-%d %H:%M} UTC"
        if inc["status"] == "resolved":
            return (
                f"Reopens the {inc['family']} incident led by {inc['lead_metric']} "
                f"(opened {opened})"
            )
        return (
            f"Joins the open {inc['family']} incident led by {inc['lead_metric']} "
            f"(since {opened})"
        )

    def resolved_note(self, inc: dict[str, Any]) -> str:
        lasted = format_duration((self.now() - inc["opened_at"]).total_seconds())
        n = len(inc["members"])
        names = ", ".join(sorted(inc["members"]))
        noun = "metric" if n == 1 else "metrics"
        return f"Incident resolved · lasted {lasted} · {n} {noun}: {names}"

    # ── helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _add_alerts(inc: dict[str, Any], members: dict[str, bool], now: datetime) -> None:
        for name, notify in members.items():
            entry = inc["members"].setdefault(name, {"first_alert": _iso(now)})
            entry.update(last_alert=_iso(now), recovered_at=None, notify_on_recovery=notify)

    def _event(self, event: str, inc: dict[str, Any], members: list[str]) -> None:
        self.events.append(
            {
                "event": event,
                "incident_id": inc["incident_id"],
                "family": inc["family"],
                "channel": inc["channel"],
                "lead": inc["lead_metric"],
                "members": sorted(members),
            }
        )

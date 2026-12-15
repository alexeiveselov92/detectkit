"""Label-free health of a metric's monitoring — the overview's headline numbers.

Most monitored metrics never get incident labels, so recall and false-alert
rate say nothing about them. The headline numbers are therefore built from the
replayed alert timeline alone (RFC 0001 phase 4, RFC 0003 phase 3):

- **alerts a week**: how often this monitor would interrupt someone;
- **open**: whether an anomaly alert is still unresolved at the end of the window,
  the "failing test" right now;
- **time in alert**: the share of the window spent inside an anomaly alert, from
  its fire to its recovery, or to the window's end while it's open;
- **longest quiet**: the longest stretch with no anomaly alert, the window edges
  included;
- **status**, one per metric, in precedence order:

  | status | when |
  |---|---|
  | `disabled` | the config is disabled |
  | `error` | the stats failed to compute |
  | `no_data` | nothing loaded |
  | `stale` | the newest point is behind by more than two intervals beyond its own bucket and `loading_delay` |
  | `alerting` | an alert is open |
  | `noisy` | more than :data:`NOISY_ALERTS_PER_WEEK`, or in alert more than :data:`NOISY_TIME_IN_ALERT` of the time |
  | `quiet` | no anomaly alert in the window |
  | `ok` | otherwise |

The thresholds are deliberately simple heuristics, surfaced with a reason string,
so a person can always see why a metric got its status.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

NOISY_ALERTS_PER_WEEK = 3.0
NOISY_TIME_IN_ALERT = 0.15
STALE_INTERVALS = 2
_DAY_MS = 86_400_000


def alert_activity(
    events: Iterable[tuple[str, int, str]], *, start_ms: int, end_ms: int
) -> dict[str, Any]:
    """Spans, openness and quiet stretches from ``(config_id, ts_ms, kind)`` events.

    One alert per config at a time: an ``anomaly`` event opens it (a repeat while
    open — a cooldown re-fire — keeps the same span) and a ``recovery`` or the
    replay's ``resolved`` marker (emitted with ``track_resolution`` even when
    recovery notifications are off) closes it. ``no_data`` events are about the
    data, not the metric, and are ignored here.
    """
    by_config: dict[str, list[tuple[int, str]]] = {}
    fires: list[int] = []
    for config_id, ts, kind in events:
        if kind in ("anomaly", "recovery", "resolved"):
            by_config.setdefault(config_id, []).append((ts, kind))
        if kind == "anomaly":
            fires.append(ts)

    spans: list[tuple[int, int]] = []
    open_now = False
    for evs in by_config.values():
        opened: int | None = None
        for ts, kind in sorted(evs):
            if kind == "anomaly" and opened is None:
                opened = ts
            elif kind in ("recovery", "resolved") and opened is not None:
                spans.append((opened, ts))
                opened = None
        if opened is not None:
            spans.append((opened, end_ms))
            open_now = True

    covered = 0
    last_end = start_ms
    for s, e in sorted(spans):
        s, e = max(s, last_end), min(e, end_ms)
        if e > s:
            covered += e - s
            last_end = e
    window = max(end_ms - start_ms, 1)

    edges = [start_ms, *sorted(fires), end_ms]
    quiet = max(b - a for a, b in zip(edges, edges[1:], strict=False))
    return {
        "open": open_now,
        "time_in_alert": covered / window,
        "longest_quiet_days": max(quiet, 0) / _DAY_MS,
    }


def metric_health(row: dict[str, Any]) -> dict[str, str]:
    """One status + a human reason for an overview row (see the module table)."""
    if not row.get("enabled", True):
        return {"status": "disabled", "reason": "enabled: false in the config"}
    if row.get("error"):
        return {"status": "error", "reason": str(row["error"])}
    if row.get("last_point") is None:
        return {"status": "no_data", "reason": "no datapoints loaded yet"}
    interval = row.get("interval_seconds") or 0
    lag = row.get("lag_seconds")
    if lag is not None and interval > 0:
        # The newest point's timestamp is its bucket's start: the point can't exist
        # before the bucket ends (one interval) plus the maturity delay. Net both out
        # (ui format.ts effectiveLagSeconds is the same rule).
        behind = lag - (row.get("loading_delay_seconds") or 0) - interval
        if behind > STALE_INTERVALS * interval:
            hours = behind / 3600
            return {"status": "stale", "reason": f"newest point is {hours:.1f} h behind"}
    alerts = row.get("alerts") or {}
    if alerts.get("open"):
        return {"status": "alerting", "reason": "an anomaly alert is open"}
    per_week = alerts.get("per_week")
    share = row.get("time_in_alert")
    if per_week is not None and per_week > NOISY_ALERTS_PER_WEEK:
        return {
            "status": "noisy",
            "reason": f"{per_week:.1f} alerts a week (> {NOISY_ALERTS_PER_WEEK:g})",
        }
    if share is not None and share > NOISY_TIME_IN_ALERT:
        return {
            "status": "noisy",
            "reason": f"in alert {share:.0%} of the time (> {NOISY_TIME_IN_ALERT:.0%})",
        }
    if not alerts.get("anomaly"):
        return {"status": "quiet", "reason": "no anomaly alert in the window"}
    return {"status": "ok", "reason": f"{per_week or 0:.1f} alerts a week"}


def summarize(rows: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Count rows per status (for a project-level headline)."""
    out: dict[str, int] = {}
    for row in rows:
        status = (row.get("health") or {}).get("status", "no_data")
        out[status] = out.get(status, 0) + 1
    return out

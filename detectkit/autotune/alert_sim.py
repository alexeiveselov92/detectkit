"""A pure alert-rule simulation over point flags, for the profile engine's backtest.

It mirrors the pipeline's decision closely enough to count alerts, not to render
them. A streak of ``consecutive`` flagged points fires. So does, with the
fraction rule, a flagged latest point whose trailing ``window`` holds at least
``share`` flagged points; missing slots count in the denominator. One alert stays
open until recovery: a clean latest point and, with the fraction rule, the window
share below half the threshold. Cooldown is not modeled; with recovery-gated
alerts it rarely changes a count.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class AlertRule:
    consecutive: int = 3
    window: int | None = None
    share: float | None = None


@dataclass(frozen=True)
class SimAlert:
    onset: int
    fire: int
    end: int  # exclusive; len(flags) while still open


def simulate_alerts(flags: np.ndarray, rule: AlertRule) -> list[SimAlert]:
    f = np.asarray(flags, dtype=bool)
    n = len(f)
    csum = np.concatenate([[0], np.cumsum(f)])
    k = max(1, rule.consecutive)
    alerts: list[SimAlert] = []
    open_at: tuple[int, int] | None = None
    for i in range(n):
        hits = 0
        lo = 0
        if rule.window:
            lo = max(0, i - rule.window + 1)
            hits = int(csum[i + 1] - csum[lo])
        if open_at is None:
            streak = i + 1 >= k and int(csum[i + 1] - csum[i + 1 - k]) == k
            share = bool(rule.window and rule.share and f[i] and hits >= rule.share * rule.window)
            if streak or share:
                if streak:
                    onset = i
                    while onset > 0 and f[onset - 1]:
                        onset -= 1
                else:
                    onset = lo + int(np.argmax(f[lo : i + 1]))
                open_at = (onset, i)
        else:
            clean = not f[i]
            if rule.window and rule.share:
                clean = clean and hits < rule.share * rule.window / 2
            if clean:
                alerts.append(SimAlert(open_at[0], open_at[1], i))
                open_at = None
    if open_at is not None:
        alerts.append(SimAlert(open_at[0], open_at[1], n))
    return alerts


def incident_segments(y_true: np.ndarray) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    start = None
    for i, v in enumerate(np.asarray(y_true, dtype=bool)):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(y_true)))
    return out


def alert_event_f1(alerts: list[SimAlert], y_true: np.ndarray) -> float:
    """Incidents caught by an overlapping alert vs alerts that overlap no incident."""
    segs = incident_segments(y_true)
    if not segs:
        return 0.0
    caught = sum(any(a.onset < e and a.end > s for a in alerts) for s, e in segs)
    false = sum(not any(a.onset < e and a.end > s for s, e in segs) for a in alerts)
    recall = caught / len(segs)
    precision = (len(alerts) - false) / len(alerts) if alerts else 0.0
    return 2 * recall * precision / (recall + precision) if recall + precision else 0.0

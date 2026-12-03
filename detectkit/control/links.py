"""Learned co-anomaly links between metrics (RFC 0002 phase 3a).

Lineage and shared source tables say which metrics are related **by structure**. A
learned link says which ones *tend to break together* although nothing structural
ties them — sessions and rounds of one product, say. It is evidence, never a
declaration, so it is advisory: shown by ``get_related_metrics`` and used as a
``co_anomaly`` edge by the anomaly events only when the project opts in
(``correlation.learned_links``).

The test, per ordered pair A → B (co-breaking is asymmetric: a small metric may
always break with a big one but not the other way round):

- **episodes** are the alert-like anomaly episodes of the events read: the alert
  quorum held for at least the block's ``consecutive_anomalies`` points. No-data
  episodes don't count — an outage co-occurs with everything on one database;
- **share** = the fraction of A's episodes that a B episode overlaps (± the events'
  tolerance), on a grid of the finer of the two intervals over the span both
  metrics cover;
- **null** = the same share against :data:`SHIFTS` circular shifts of B's coverage
  by one day to (span − one day), which keeps B's rate and its daily rhythm;
- kept when A has at least :data:`MIN_EPISODES` episodes, ``p < MAX_P`` and
  ``lift = share / mean(null) >= MIN_LIFT`` — the constants the phase 0 audit
  scored (``benchmarks/correlation_audit.py``).

Pairs inside a lineage family are never learned (the relation is known; counting
it again would be the false evidence the RFC exists to prevent), nor pairs in no
common scope. The RNG is seeded from the pair, so a rerun on the same data learns
the same links. Pure numpy, no state.
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from detectkit.control.events import TOLERANCE_POINTS, Episode

SHIFTS = 200
MAX_P = 0.01
MIN_EPISODES = 5
MIN_LIFT = 2.0
DAY_SECONDS = 86400


@dataclass(frozen=True)
class Link:
    """A → B: B tends to be anomalous when A is."""

    metric: str
    linked_metric: str
    share: float  # of A's episodes, the fraction a B episode overlapped
    lift: float  # share over the shifted-null mean
    p_value: float
    episodes: int  # A's episodes in the shared span
    co_episodes: int  # of those, overlapped by B
    lag_seconds: float | None  # median (B onset - A onset) over the overlaps
    window_start: datetime
    window_end: datetime

    def evidence(self) -> dict[str, Any]:
        return {
            "share": round(self.share, 4),
            "lift": round(self.lift, 3),
            "p_value": round(self.p_value, 4),
            "episodes": self.episodes,
            "co_episodes": self.co_episodes,
            "lag_seconds": self.lag_seconds,
        }


def _seed(a: str, b: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{a}->{b}".encode()).digest()[:8], "big")


def _pair_link(
    a: str,
    b: str,
    eps_a: list[Episode],
    eps_b: list[Episode],
    lo: datetime,
    hi: datetime,
    step: int,
    tol: int,
) -> Link | None:
    n = int((hi - lo).total_seconds() // step) + 1
    day = max(1, DAY_SECONDS // step)
    if n < 3 * day:
        return None  # under three days in common: no room for a meaningful shift

    def idx(t: datetime) -> int:
        return int((t - lo).total_seconds() // step)

    a_rng = [(idx(e.start), idx(e.end)) for e in eps_a if lo <= e.start and e.end <= hi]
    if len(a_rng) < MIN_EPISODES:
        return None
    cover = np.zeros(n, dtype=np.int64)
    for e in eps_b:
        i0, i1 = max(0, idx(e.start) - tol), min(n - 1, idx(e.end) + tol)
        if i0 <= i1:
            cover[i0 : i1 + 1] = 1
    if not cover.any():
        return None
    starts = np.array([s for s, _ in a_rng], dtype=np.int64)
    lengths = np.array([e - s + 1 for s, e in a_rng], dtype=np.int64)
    doubled = np.concatenate(([0], np.cumsum(np.concatenate((cover, cover)))))

    def hits(shift: np.ndarray) -> np.ndarray:
        """(shifts, episodes): does B's coverage, rolled by *shift*, touch the episode?"""
        s = (starts[None, :] - shift[:, None]) % n
        return (doubled[s + lengths[None, :]] - doubled[s]) > 0

    observed = hits(np.zeros(1, dtype=np.int64))[0]
    share = float(observed.mean())
    if share == 0.0:
        return None
    rng = np.random.default_rng(_seed(a, b))
    null = hits(rng.integers(day, n - day, size=SHIFTS)).mean(axis=1)
    p_value = float((null >= share).mean())
    lift = share / max(float(null.mean()), 1e-9)
    if p_value >= MAX_P or lift < MIN_LIFT:
        return None
    slack = timedelta(seconds=tol * step)
    lags = []
    for e in (e for e in eps_a if lo <= e.start and e.end <= hi):
        near = [
            (f.start - e.start).total_seconds()
            for f in eps_b
            if f.start - slack <= e.end and e.start - slack <= f.end
        ]
        if near:
            lags.append(min(near, key=abs))
    return Link(
        metric=a,
        linked_metric=b,
        share=share,
        lift=lift,
        p_value=p_value,
        episodes=len(a_rng),
        co_episodes=int(observed.sum()),
        lag_seconds=float(np.median(lags)) if lags else None,
        window_start=lo,
        window_end=hi,
    )


def learn_links(
    episodes: list[Episode],
    spans: dict[str, tuple[datetime, datetime, int]],
    min_points: dict[str, int],
    skip: Callable[[str, str], bool],
) -> list[Link]:
    """Every kept link among the metrics in *spans*, sorted by (metric, linked_metric).

    *spans* maps a metric to ``(window start, window end, interval seconds)``;
    *min_points* to the episode length that counts (the alert rule's consecutive
    points); *skip(a, b)* is true for a pair that must not be learned (one lineage
    family, or no common scope).
    """
    by_metric: dict[str, list[Episode]] = {m: [] for m in spans}
    for e in episodes:
        if (
            e.kind == "anomaly"
            and e.metric in by_metric
            and e.points >= min_points.get(e.metric, 1)
        ):
            by_metric[e.metric].append(e)
    links: list[Link] = []
    for a, b in itertools.permutations(sorted(spans), 2):
        if len(by_metric[a]) < MIN_EPISODES or not by_metric[b] or skip(a, b):
            continue
        start_a, end_a, step_a = spans[a]
        start_b, end_b, step_b = spans[b]
        lo, hi = max(start_a, start_b), min(end_a, end_b)
        if hi <= lo:
            continue
        step = min(step_a, step_b)
        tol = -(-TOLERANCE_POINTS * max(step_a, step_b) // step)  # the events' slack
        link = _pair_link(a, b, by_metric[a], by_metric[b], lo, hi, step, tol)
        if link is not None:
            links.append(link)
    return links

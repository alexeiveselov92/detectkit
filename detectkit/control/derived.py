"""The "looks derived" lint (RFC 0002 phase 3b).

Lineage is declared, never inferred, because a minor slice can't be told from an
unrelated metric by its numbers (Case C-003). So a project whose metrics don't
declare lineage has no families, and the anomaly events can't put a total and its
slices together. This lint is the **net** under that rule: over the stored series of
every pair with no lineage relation, it flags the pairs whose numbers look
structural, so someone declares the lineage or confirms the two are independent
(``correlation.independent``). It catches a dominant slice; it misses a minor one,
which only a declaration can tell.

A pair is flagged when either holds over the points both metrics have:

- **contained** — the smaller metric is at most the larger one at
  :data:`MIN_CONTAINED` of the points, and its share of the larger one is stable
  (the median absolute deviation of the share is at most :data:`MAX_SHARE_SPREAD`
  of the median share): one looks like a slice of the other. Only when the larger
  metric itself moves (its median absolute deviation is at least
  :data:`MIN_LEVEL_VARIATION` of its median): two flat series, such as counts of
  configured items that stay 1 and 21 for weeks, keep any share "stable" and say
  nothing about each other (Case C-004);
- **moves together** — the correlation of the two metrics' seasonal residuals
  (value over the trailing week's median at the same hour of day, minus one) is at
  least :data:`MIN_RESIDUAL_CORR`: they deviate from their rhythms as one.

These are the thresholds the phase 0 audit scored (``benchmarks/correlation_audit.py``
``lint_pairs``). Only pairs on the same interval are compared (a derived metric
shares its source's grid), and only with :data:`MIN_POINTS` points in common. Pure
numpy, no state.
"""

from __future__ import annotations

import itertools
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

MIN_POINTS = 100
MIN_CONTAINED = 0.99
MAX_SHARE_SPREAD = 0.05
MIN_LEVEL_VARIATION = 0.05
MIN_RESIDUAL_CORR = 0.95
MIN_BASELINE_SAMPLES = 3

HOUR = 3600
DAY = 86400
WEEK = 7 * DAY


@dataclass(frozen=True)
class Series:
    """One metric's stored values on its grid (``ts`` in epoch seconds, ascending)."""

    ts: np.ndarray
    values: np.ndarray
    interval: int


@dataclass(frozen=True)
class DerivedPair:
    """A pair whose numbers look structural. ``larger`` has the larger median value."""

    larger: str
    smaller: str
    reasons: tuple[str, ...]  # "contained", "moves_together"
    points: int
    contained: float | None  # share of points where smaller <= larger
    share: float | None  # median smaller / larger
    share_spread: float | None  # median |share - median| / median share
    residual_corr: float | None

    def evidence(self) -> dict[str, Any]:
        def r(x: float | None, n: int) -> float | None:
            return None if x is None else round(x, n)

        return {
            "reasons": list(self.reasons),
            "points": self.points,
            "contained": r(self.contained, 4),
            "share": r(self.share, 4),
            "share_spread": r(self.share_spread, 4),
            "residual_corr": r(self.residual_corr, 4),
        }

    def to_public(self) -> dict[str, Any]:
        return {"larger": self.larger, "smaller": self.smaller, **self.evidence()}


def _keys_and_lookback(ts: np.ndarray, interval: int) -> tuple[np.ndarray, int]:
    """The seasonal key of each point and how far back its baseline reaches."""
    if interval < DAY:
        return (ts // HOUR) % 24, WEEK  # the hour of day, over the trailing week
    if interval < WEEK:
        return (ts // DAY + 3) % 7, 4 * WEEK  # the weekday, over four weeks
    return np.zeros(len(ts), dtype=np.int64), 8 * interval


def seasonal_residual(series: Series) -> np.ndarray:
    """``value / median(same key over the lookback) - 1``; NaN where it can't be said."""
    ts, values = series.ts, series.values
    out = np.full(len(ts), np.nan)
    if len(ts) == 0:
        return out
    keys, lookback = _keys_and_lookback(ts, series.interval)
    for key in np.unique(keys):
        idx = np.flatnonzero(keys == key)
        gts, gv = ts[idx], values[idx]
        lo = np.searchsorted(gts, gts - lookback, side="left")
        width = np.arange(len(idx)) - lo  # how many earlier same-key points are in reach
        m = int(width.max())
        if m < MIN_BASELINE_SAMPLES:
            continue
        padded = np.concatenate((np.full(m, np.nan), gv))
        win = np.lib.stride_tricks.sliding_window_view(padded, m)[: len(idx)].copy()
        win[np.arange(m)[None, :] < (m - width)[:, None]] = np.nan  # older than the lookback
        enough = np.isfinite(win).sum(axis=1) >= MIN_BASELINE_SAMPLES
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN rows
            base = np.nanmedian(win, axis=1)
        ok = enough & np.isfinite(gv) & (base > 0)
        out[idx[ok]] = gv[ok] / base[ok] - 1.0
    return out


def lint_pair(
    name_a: str,
    a: Series,
    name_b: str,
    b: Series,
    residuals: dict[str, np.ndarray] | None = None,
) -> DerivedPair | None:
    """The verdict on one pair, or ``None`` when it doesn't look derived."""
    if a.interval != b.interval:
        return None
    _common, ia, ib = np.intersect1d(a.ts, b.ts, assume_unique=True, return_indices=True)
    if len(ia) < MIN_POINTS:
        return None
    va, vb = a.values[ia], b.values[ib]

    reasons: list[str] = []
    contained = share = spread = None
    pos = np.isfinite(va) & np.isfinite(vb) & (va > 0) & (vb > 0)
    larger, smaller = name_a, name_b
    if pos.sum() >= MIN_POINTS:
        if np.median(va[pos]) < np.median(vb[pos]):
            larger, smaller, va, vb = name_b, name_a, vb, va
        big, small = va[pos], vb[pos]
        contained = float(np.mean(small <= big))
        ratio = small / big
        share = float(np.median(ratio))
        spread = float(np.median(np.abs(ratio - share)) / max(share, 1e-9))
        level = float(np.median(big))
        moves = float(np.median(np.abs(big - level))) >= MIN_LEVEL_VARIATION * level
        if moves and contained >= MIN_CONTAINED and spread <= MAX_SHARE_SPREAD:
            reasons.append("contained")

    res = residuals if residuals is not None else {}
    ra = res[name_a] if name_a in res else seasonal_residual(a)
    rb = res[name_b] if name_b in res else seasonal_residual(b)
    x, y = ra[ia], rb[ib]
    ok = np.isfinite(x) & np.isfinite(y)
    corr = None
    if ok.sum() >= MIN_POINTS and np.std(x[ok]) > 0 and np.std(y[ok]) > 0:
        corr = float(np.corrcoef(x[ok], y[ok])[0, 1])
        if corr >= MIN_RESIDUAL_CORR:
            reasons.append("moves_together")

    if not reasons:
        return None
    return DerivedPair(
        larger=larger,
        smaller=smaller,
        reasons=tuple(reasons),
        points=int(len(ia)),
        contained=contained,
        share=share,
        share_spread=spread,
        residual_corr=corr,
    )


def lint_derived(
    series: dict[str, Series],
    skip: Callable[[str, str], bool],
    only: str | None = None,
) -> tuple[list[DerivedPair], int]:
    """Every flagged pair among *series*, and how many pairs were compared.

    *skip(a, b)* is true for a pair that must not be linted (declared lineage, no
    common scope, confirmed independent). *only* limits the lint to the pairs that
    involve that metric. Pairs on different intervals are not compared.
    """
    pairs = [
        (a, b)
        for a, b in itertools.combinations(sorted(series), 2)
        if (only is None or only in (a, b))
        and series[a].interval == series[b].interval
        and not skip(a, b)
    ]
    residuals = {name: seasonal_residual(series[name]) for name in {n for p in pairs for n in p}}
    flagged: list[DerivedPair] = []
    for a, b in pairs:
        pair = lint_pair(a, series[a], b, series[b], residuals)
        if pair is not None:
            flagged.append(pair)
    return flagged, len(pairs)

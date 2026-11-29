"""Label-free seasonal key selection for the ``profile`` engine (RFC 0003).

A key (``hour``, ``day_of_week``, a custom query column) is kept only when knowing
it predicts held-out values better. The history becomes a causal one-week level
plus a deviation, in the profile's transformed space. A model is a list of
additive components, each a key conjunction, whose estimate at a point is the
median of past same-combination deviations within a sample-sufficient lookback,
or 0 when that combination is too rare. The greedy search adds a key as a new
component or merges it into the last one, the same move set as the old search.
A move is kept only when it cuts the robust scale of what's left, on the second
half of the history, by ``ACCEPT_GAIN``.

No labels and no cross-validation window are involved, which is what made the
old search reject real keys (Case C-002).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from detectkit.detectors.seasonality import parse_seasonality_data
from detectkit.detectors.statistical._baseline import ComboIndex, apply_transform, combo_codes

MIN_SAMPLES_PER_COMBO = 8
ACCEPT_GAIN = 0.05
# ...and by at least this share of the no-key scale, so a late key can't win on a
# tiny residual by fitting day-level noise (a decoy correlated with a real key by
# chance over a short history).
ABS_GAIN = 0.01
MIN_LOOKBACK_DAYS = 14
MAX_LOOKBACK_DAYS = 56


def value_transform(values: np.ndarray) -> str | None:
    """``sqrt`` for small counts, ``log`` for non-negative values, else ``None``."""
    finite = values[np.isfinite(values)]
    if finite.size == 0 or np.any(finite < 0):
        return None
    integer = bool(np.all(np.abs(finite - np.round(finite)) < 1e-9))
    if integer and float(np.median(finite)) < 30:
        return "sqrt"
    return "log"


def lookback_points(cardinality: int, per_day: int) -> int:
    """About ``MIN_SAMPLES_PER_COMBO`` samples per combination, within 2–8 weeks."""
    want = int(MIN_SAMPLES_PER_COMBO * max(1, cardinality) * 1.5)
    return int(np.clip(want, MIN_LOOKBACK_DAYS * per_day, MAX_LOOKBACK_DAYS * per_day))


def _trailing_level(z: np.ndarray, width: int) -> np.ndarray:
    out = np.full(len(z), np.nan)
    floor = max(8, width // 4)
    for t in range(len(z)):
        w = z[max(0, t - width) : t]
        w = w[np.isfinite(w)]
        if w.size >= floor:
            out[t] = float(np.median(w))
    return out


def _component_estimates(r: np.ndarray, codes: np.ndarray, lookback: int) -> np.ndarray:
    index = ComboIndex(codes)
    est = np.zeros(len(r))
    for t in range(len(r)):
        vals = r[index.past(t, lookback)]
        vals = vals[np.isfinite(vals)]
        if vals.size >= MIN_SAMPLES_PER_COMBO:
            est[t] = float(np.median(vals))
    return est


def _robust_scale(r: np.ndarray) -> float:
    r = r[np.isfinite(r)]
    if r.size < 50:
        return float("inf")
    return float(1.4826 * np.median(np.abs(r - np.median(r))))


def _same_partition(a: np.ndarray, b: np.ndarray) -> bool:
    """Whether two keys split the points identically (e.g. UTC hour vs local hour)."""
    ok = (a >= 0) & (b >= 0)
    if not ok.any():
        return False
    pairs = len(set(zip(a[ok].tolist(), b[ok].tolist(), strict=True)))
    return pairs == len(np.unique(a[ok])) == len(np.unique(b[ok]))


@dataclass
class KeySelection:
    components: list[list[str]]
    lookback: int  # points: the largest component's sufficiency-sized lookback
    log: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)  # key -> why it wasn't a candidate


def select_keys(
    data: dict[str, Any],
    *,
    candidates: list[str],
    transform: str | None,
    per_day: int,
) -> KeySelection:
    values = np.asarray(data["value"], dtype=float)
    n = len(values)
    season = parse_seasonality_data(data["seasonality_data"], candidates) if candidates else {}
    codes = {k: combo_codes(season, [k], n)[0] for k in candidates if k in season}
    skipped: dict[str, str] = {}
    usable: list[str] = []
    for k in candidates:
        if k not in codes or not (codes[k] >= 0).any():
            skipped[k] = "no values in the loaded datapoints"
            continue
        twin = next((u for u in usable if _same_partition(codes[u], codes[k])), None)
        if twin is not None:
            skipped[k] = f"splits the series exactly like {twin}"
            continue
        if len(np.unique(codes[k][codes[k] >= 0])) < 2:
            skipped[k] = "a single value"
            continue
        usable.append(k)

    z = apply_transform(values, transform)
    x = z - _trailing_level(z, 7 * per_day)
    start = n // 2
    cache: dict[tuple, np.ndarray] = {}

    def comp_codes(comp: list[str]) -> np.ndarray:
        key = tuple(comp)
        if key not in cache:
            cache[key] = combo_codes(season, comp, n)[0]
        return cache[key]

    mid = (start + n) // 2

    def score(comps: list[list[str]]) -> tuple[float, float, float]:
        """Residual scale on the held-out half, and on each of its two quarters."""
        r = x.copy()
        for comp in comps:
            c = comp_codes(comp)
            card = len(np.unique(c[c >= 0]))
            r = r - _component_estimates(r, c, lookback_points(card, per_day))
        return _robust_scale(r[start:]), _robust_scale(r[start:mid]), _robust_scale(r[mid:])

    def better(new: tuple[float, float, float], old: tuple[float, float, float]) -> bool:
        # a real key helps overall by ACCEPT_GAIN *and* in both quarters, so a key
        # that only fits one stretch of noise (a decoy) is rejected
        return (
            new[0] <= old[0] * (1 - ACCEPT_GAIN)
            and old[0] - new[0] >= floor
            and new[1] < old[1]
            and new[2] < old[2]
        )

    comps: list[list[str]] = []
    base = score(comps)
    floor = ABS_GAIN * base[0]
    log = [f"no keys: residual scale {base[0]:.4f}"]
    while True:
        used = {k for c in comps for k in c}
        moves = [comps + [[k]] for k in usable if k not in used]
        if comps:
            moves += [comps[:-1] + [comps[-1] + [k]] for k in usable if k not in used]
        best, best_m = base, None
        for m in moves:
            sc = score(m)
            log.append(
                f"{' + '.join('×'.join(c) for c in m)}: {sc[0]:.4f} "
                f"(quarters {sc[1]:.4f} / {sc[2]:.4f})"
            )
            if sc[0] < best[0] and better(sc, base):
                best, best_m = sc, m
        if best_m is None:
            break
        log.append(
            f"kept {' + '.join('×'.join(c) for c in best_m)} ({1 - best[0] / base[0]:.0%} better)"
        )
        comps, base = best_m, best

    lookback = 0
    for comp in comps:
        c = comp_codes(comp)
        lookback = max(lookback, lookback_points(len(np.unique(c[c >= 0])), per_day))
    return KeySelection(comps, lookback, log, skipped)

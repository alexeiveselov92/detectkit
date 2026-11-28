"""Synthetic series shaped like product metrics, for the autotune audit.

The public benchmarks (NAB, Yahoo) are mostly infrastructure telemetry. Product
metrics look different: a strong **daily and weekly rhythm** (night troughs,
weekend dips), multiplicative noise, slow growth, sparse low-volume counts,
permanent level shifts after a launch, and incidents that are drops or surges
lasting hours rather than single-point spikes. These generators produce that
shape deterministically, with labels, plus the per-point ``hour`` /
``day_of_week`` seasonality keys detectkit's loader would attach.

Every series spans ``weeks`` weeks. Incidents are placed in both the first 60 %
(for supervised tuning) and the last 40 % (the held-out evaluation part), so
an audit can tune on the head and judge on the tail without leakage.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

EVAL_SPLIT = 0.6  # tune on [0, split), evaluate on [split, n)


@dataclass
class ProductSeries:
    name: str
    family: str
    step_seconds: int
    timestamps: np.ndarray  # datetime64[ms]
    values: np.ndarray  # float64
    y_true: np.ndarray  # bool
    seasonality_data: np.ndarray  # object array of JSON strings, one key per `keys`
    has_rhythm: bool  # ground truth: does the series have a daily/weekly rhythm
    keys: list[str] = field(default_factory=lambda: ["hour", "day_of_week"])
    true_keys: list[str] = field(default_factory=list)  # the keys that really drive it
    notes: dict = field(default_factory=dict)

    @property
    def split(self) -> int:
        return int(len(self.values) * EVAL_SPLIT)


_START = np.datetime64("2026-03-02T00:00:00", "ms")  # a Monday


def _grid(weeks: int, step_seconds: int) -> np.ndarray:
    n = weeks * 7 * 86400 // step_seconds
    return _START + np.arange(n, dtype=np.int64) * np.int64(step_seconds * 1000)


def _encode(keys: dict[str, np.ndarray]) -> np.ndarray:
    names = list(keys)
    cols = [keys[k] for k in names]
    return np.array(
        [
            json.dumps({k: int(v[i]) for k, v in zip(names, cols, strict=True)})
            for i in range(len(cols[0]))
        ],
        dtype=object,
    )


def _season_keys(ts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    secs = (ts - np.datetime64("1970-01-01T00:00:00", "ms")).astype(np.int64) // 1000
    hour = (secs // 3600) % 24
    dow = ((secs // 86400) + 3) % 7  # 1970-01-01 was a Thursday → Monday = 0
    return hour, dow, _encode({"hour": hour, "day_of_week": dow})


def _rhythm(hour: np.ndarray, dow: np.ndarray, ts: np.ndarray, weekend: float) -> np.ndarray:
    """A daily curve (night trough, evening peak) times a weekend dip, in (0, 1]."""
    secs = (ts - np.datetime64("1970-01-01T00:00:00", "ms")).astype(np.int64) // 1000
    frac = (secs % 86400) / 86400.0
    daily = 0.55 - 0.45 * np.cos(2 * np.pi * (frac - 0.08)) + 0.12 * np.sin(4 * np.pi * frac)
    daily = np.clip(daily, 0.08, None)
    week = np.where(dow >= 5, weekend, 1.0)
    return daily * week


def _place(
    rng: np.random.Generator, n: int, per_point: int, count_head: int, count_tail: int, hours: tuple
) -> list[tuple[int, int]]:
    """Non-overlapping incident spans: some in the head, some in the tail."""
    split = int(n * EVAL_SPLIT)
    spans: list[tuple[int, int]] = []

    def pick(lo: int, hi: int, k: int) -> None:
        tries = 0
        while k > 0 and tries < 200:
            tries += 1
            length = int(rng.integers(hours[0], hours[1] + 1)) * per_point
            start = int(rng.integers(lo, max(lo + 1, hi - length)))
            end = start + length
            if any(not (end + per_point * 6 <= s or start >= e + per_point * 6) for s, e in spans):
                continue
            spans.append((start, end))
            k -= 1

    week = 7 * 24 * per_point
    pick(min(week, split // 2), split - per_point * 6, count_head)  # leave a week of warm-up
    pick(split + per_point * 6, n - per_point * 2, count_tail)
    return sorted(spans)


def _apply(values: np.ndarray, spans: list[tuple[int, int]], factors: list[float]) -> np.ndarray:
    out = values.copy()
    for (s, e), f in zip(spans, factors, strict=True):
        out[s:e] = out[s:e] * f
    return out


def _labels(n: int, spans: list[tuple[int, int]]) -> np.ndarray:
    y = np.zeros(n, dtype=bool)
    for s, e in spans:
        y[s:e] = True
    return y


def _make(
    rng: np.random.Generator,
    family: str,
    idx: int,
    *,
    weeks: int,
    step_seconds: int,
) -> ProductSeries:
    ts = _grid(weeks, step_seconds)
    n = len(ts)
    per_hour = 3600 // step_seconds
    hour, dow, sdata = _season_keys(ts)
    has_rhythm = True
    level = float(rng.uniform(400, 4000))
    rhythm = _rhythm(hour, dow, ts, weekend=float(rng.uniform(0.55, 0.85)))
    noise = float(rng.uniform(0.04, 0.09))

    keys = ["hour", "day_of_week"]
    true_keys = ["hour", "day_of_week"]
    if family == "custom_cycle":
        # Case C-002's shape: hour of day + a custom 3-valued cycle key from the query
        # (rotates 1→2→3 but restarts at random, so no calendar lag finds it), no
        # weekend effect, plus a decoy key with no effect at all.
        days = n // (24 * per_hour) + 1
        cyc, cur = [], 0
        for _ in range(days):
            cur = 1 if (cur == 0 or cur == 3 or rng.random() < 0.15) else cur + 1
            cyc.append(cur)
        day_idx = np.arange(n) // (24 * per_hour)
        cycle_day = np.asarray(cyc)[day_idx]
        decoy = rng.integers(0, 4, size=days)[day_idx]
        effect = np.array([0.0, 1.0, 1.45, 0.65])[cycle_day]
        daily_only = _rhythm(hour, dow, ts, weekend=1.0)
        base = level * daily_only * effect * np.exp(rng.normal(0, noise, n))
        spans = _place(rng, n, per_hour, 2, 3, (2, 5))
        values = _apply(base, spans, [float(rng.choice([0.6, 1.5])) for _ in spans])
        keys = ["hour", "day_of_week", "cycle_day", "decoy"]
        true_keys = ["hour", "cycle_day"]
        sdata = _encode({"hour": hour, "day_of_week": dow, "cycle_day": cycle_day, "decoy": decoy})
    elif family == "clean_seasonal":
        values = level * rhythm * np.exp(rng.normal(0, noise, n))
        spans: list[tuple[int, int]] = []
    elif family == "ar_nonseasonal":
        has_rhythm = False
        true_keys = []
        x = np.zeros(n)
        phi = float(rng.uniform(0.5, 0.85))
        for i in range(1, n):
            x[i] = phi * x[i - 1] + rng.normal(0, 1)
        values = level * (1 + 0.04 * x)
        spans = _place(rng, n, per_hour, 2, 3, (2, 5))
        values = _apply(values, spans, [float(rng.choice([0.7, 1.35])) for _ in spans])
    elif family == "low_volume":
        lam = float(rng.uniform(2, 6)) * rhythm / rhythm.mean()
        spans = _place(rng, n, per_hour, 2, 3, (3, 6))
        lam = _apply(lam, spans, [float(rng.choice([0.0, 0.15, 2.6])) for _ in spans])
        values = rng.poisson(lam).astype(float)
    else:
        trend = 1.0
        if family == "trend_seasonal":
            trend = 1.0 + float(rng.uniform(0.4, 0.8)) * np.arange(n) / n
        base = level * rhythm * trend * np.exp(rng.normal(0, noise, n))
        spans = _place(rng, n, per_hour, 2, 3, (2, 5))
        factors = [float(rng.choice([0.55, 0.65, 1.45, 1.6])) for _ in spans]
        values = _apply(base, spans, factors)
        if family == "level_shift":
            # a permanent step in the tail (a launch); only its first hours are an incident
            at = int(n * EVAL_SPLIT) + int(rng.integers(per_hour * 24, per_hour * 72))
            values = values.copy()
            values[at:] *= float(rng.choice([0.75, 1.3]))
            spans = sorted(spans + [(at, at + 3 * per_hour)])
            spans = [s for s in spans if not (s[0] > at and s[0] < at + 6 * per_hour)]
    y = _labels(n, spans)
    step_label = f"{step_seconds // 60}m" if step_seconds < 3600 else "1h"
    return ProductSeries(
        name=f"{family}-{step_label}-{idx}",
        family=family,
        step_seconds=step_seconds,
        timestamps=ts,
        values=np.asarray(values, dtype=float),
        y_true=y,
        seasonality_data=sdata,
        has_rhythm=has_rhythm,
        keys=keys,
        true_keys=true_keys,
        notes={"incidents": len(spans)},
    )


FAMILIES = (
    "custom_cycle",
    "seasonal",
    "trend_seasonal",
    "level_shift",
    "low_volume",
    "clean_seasonal",
    "ar_nonseasonal",
)


def load_product(
    seed: int = 11, per_family: int = 3, weeks: int = 14, include_10min: bool = True
) -> list[ProductSeries]:
    """``per_family`` hourly series per family, plus one 10-minute seasonal series each."""
    rng = np.random.default_rng(seed)
    out = []
    for family in FAMILIES:
        for i in range(per_family):
            out.append(_make(rng, family, i, weeks=weeks, step_seconds=3600))
    if include_10min:
        for family in ("seasonal", "clean_seasonal"):
            out.append(_make(rng, family, 0, weeks=6, step_seconds=600))
    return out

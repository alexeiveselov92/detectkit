"""Autotune audit: does per-metric search beat a fixed, profile-picked recipe?

Measures **alerts**, not flags: every variant's point flags go through the
same alert-rule simulation (``consecutive_anomalies``, optionally OR-ed with the
fraction rule, one alert per incident until recovery), and alerts are scored on
the held-out tail of each series (the last 40 %; tuning only ever sees the
head), as a person reading the alert channel would judge them:

- **recall** — share of tail incidents an alert overlapped;
- **false alerts per week** — alerts overlapping no incident;
- **alert precision** and the resulting **F1**;
- **latency** — hours from incident start to the alert firing.

Variants:

- ``default_mad`` — ``type: mad`` with library defaults (window 100), default rule;
- ``template_mad`` — what ``dtk init`` writes (threshold 3, a one-day window);
- ``autotune_unsup`` / ``autotune_unsup_nocols`` — today's autotune with no
  labels, with the ``hour`` / ``day_of_week`` seasonality columns declared, and
  without (a metric whose author didn't declare them);
- ``autotune_sup`` — today's autotune with the head's incidents as labels;
- ``recipe_autoreg`` — ``autoreg`` defaults (clamp on), threshold 3, default rule;
- ``recipe_profile`` — no search: a cheap profile of the head (period found by
  autocorrelation, variance-stabilizing transform by value type) picks a
  benchmark-local **seasonal-baseline** detector when a daily/weekly period is
  present (the residual against the median of the same phase over the last 4
  periods, robust trailing scale, clamp) and ``recipe_autoreg`` otherwise;
- ``recipe_profile_share`` — the same, with the fraction alert rule OR-ed in.

``python -m benchmarks.autotune_audit`` writes a markdown + JSON report to
``benchmarks/results/``. Dev tooling only; nothing here ships in the wheel.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from benchmarks.product_synth import ProductSeries, load_product
from detectkit.autotune.crossval import predictions_from_results
from detectkit.autotune.labels import IncidentLabels, parse_incident_labels
from detectkit.autotune.runner import autotune_from_data
from detectkit.config.metric_config import AutoTuneConfig
from detectkit.core.interval import Interval
from detectkit.detectors.factory import DetectorFactory

RESULTS_DIR = Path(__file__).parent / "results"


# ── alert rule simulation ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Rule:
    consecutive: int = 3
    window: int | None = None  # fraction rule, in grid points
    share: float | None = None


@dataclass(frozen=True)
class Alert:
    onset: int
    fire: int
    end: int  # exclusive; n when still open


def simulate_alerts(flags: np.ndarray, rule: Rule) -> list[Alert]:
    """One alert per incident: fire on the rule, stay open until recovery.

    Mirrors the pipeline's semantics closely enough to compare variants: a
    consecutive streak of ``rule.consecutive`` flagged points fires; with the
    fraction rule, so does a latest flagged point whose trailing window holds at
    least ``share`` flagged points (missing slots count in the denominator);
    recovery needs a clean latest point and, with the fraction rule, the window
    share below half the threshold.
    """
    n = len(flags)
    f = np.asarray(flags, dtype=bool)
    csum = np.concatenate([[0], np.cumsum(f)])
    alerts: list[Alert] = []
    open_at: tuple[int, int] | None = None
    k = max(1, rule.consecutive)
    for i in range(n):
        win_hits = 0
        if rule.window:
            lo = max(0, i - rule.window + 1)
            win_hits = int(csum[i + 1] - csum[lo])
        if open_at is None:
            fire = i + 1 >= k and int(csum[i + 1] - csum[i + 1 - k]) == k
            share_fire = bool(
                rule.window and rule.share and f[i] and win_hits >= rule.share * rule.window
            )
            if fire or share_fire:
                onset = i
                if fire:
                    while onset > 0 and f[onset - 1]:
                        onset -= 1
                else:
                    lo = max(0, i - rule.window + 1)  # type: ignore[operator]
                    onset = lo + int(np.argmax(f[lo : i + 1]))
                open_at = (onset, i)
        else:
            clean = not f[i]
            if rule.window and rule.share:
                clean = clean and win_hits < rule.share * rule.window / 2
            if clean:
                alerts.append(Alert(open_at[0], open_at[1], i))
                open_at = None
    if open_at is not None:
        alerts.append(Alert(open_at[0], open_at[1], n))
    return alerts


def _segments(y: np.ndarray) -> list[tuple[int, int]]:
    out, start = [], None
    for i, v in enumerate(y):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(y)))
    return out


@dataclass
class Score:
    incidents: int
    caught: int
    alerts: int
    false_alerts: int
    eval_weeks: float
    latency_hours: list[float] = field(default_factory=list)

    @property
    def recall(self) -> float | None:
        return None if self.incidents == 0 else self.caught / self.incidents

    @property
    def precision(self) -> float | None:
        return None if self.alerts == 0 else (self.alerts - self.false_alerts) / self.alerts

    @property
    def fa_per_week(self) -> float:
        return self.false_alerts / self.eval_weeks if self.eval_weeks else 0.0


def score_alerts(series: ProductSeries, alerts: list[Alert]) -> Score:
    split = series.split
    all_segs = _segments(series.y_true)
    tail_segs = [s for s in all_segs if s[0] >= split]
    tail_alerts = [a for a in alerts if a.fire >= split]

    def overlaps(a: Alert, seg: tuple[int, int]) -> bool:
        return a.onset < seg[1] and a.end > seg[0]

    caught, lat = 0, []
    for seg in tail_segs:
        hits = [a for a in tail_alerts if overlaps(a, seg)]
        if hits:
            caught += 1
            fire = min(a.fire for a in hits)
            lat.append(max(0, fire - seg[0]) * series.step_seconds / 3600.0)
    false = sum(1 for a in tail_alerts if not any(overlaps(a, s) for s in all_segs))
    weeks = (len(series.values) - split) * series.step_seconds / (7 * 86400)
    return Score(len(tail_segs), caught, len(tail_alerts), false, weeks, lat)


# ── detectors ───────────────────────────────────────────────────────────────


def _data(series: ProductSeries, *, cols: bool, end: int | None = None) -> dict[str, Any]:
    sl = slice(0, end)
    n = len(series.values[sl])
    return {
        "timestamp": series.timestamps[sl],
        "value": series.values[sl],
        "seasonality_data": (
            series.seasonality_data[sl] if cols else np.array(["{}"] * n, dtype=object)
        ),
        "seasonality_columns": list(series.keys) if cols else [],
    }


def run_library_detector(
    series: ProductSeries, dtype: str, params: dict[str, Any], *, cols: bool
) -> np.ndarray:
    detector = DetectorFactory.create(dtype, params)
    results = detector.detect(_data(series, cols=cols))
    flags, _score, valid = predictions_from_results(results)
    return flags & valid


def _transform(values: np.ndarray, kind: str) -> np.ndarray:
    if kind == "log":
        return np.log(np.clip(values, 0, None) + 1.0)
    if kind == "sqrt":  # Anscombe: Poisson counts → ~unit variance
        return 2.0 * np.sqrt(np.clip(values, 0, None) + 3.0 / 8.0)
    return values.astype(float)


def profile(series: ProductSeries) -> dict[str, Any]:
    """Cheap, deterministic facts about the head: value type and period."""
    head = series.values[: series.split]
    finite = head[np.isfinite(head)]
    integer = bool(finite.size) and bool(np.all(np.abs(finite - np.round(finite)) < 1e-9))
    nonneg = bool(finite.size) and bool(np.all(finite >= 0))
    if integer and nonneg and float(np.median(finite)) < 30:
        kind = "sqrt"
    elif nonneg:
        kind = "log"
    else:
        kind = "raw"
    z = _transform(head, kind)
    per_hour = 3600 // series.step_seconds
    day, week = 24 * per_hour, 168 * per_hour
    acf: dict[str, float] = {}
    if len(z) > 2 * week:
        kernel = np.ones(week) / week
        trend = np.convolve(np.nan_to_num(z, nan=np.nanmean(z)), kernel, mode="same")
        x = z - trend
        x = x[week // 2 : -week // 2]
        x = x - np.nanmean(x)
        for name, lag in (("day", day), ("week", week)):
            a, b = x[lag:], x[:-lag]
            ok = np.isfinite(a) & np.isfinite(b)
            acf[name] = float(np.corrcoef(a[ok], b[ok])[0, 1]) if ok.sum() > 10 else 0.0
    period = None
    if acf.get("week", 0) >= 0.3 and acf["week"] >= acf.get("day", 0) - 0.1:
        period = week
    elif acf.get("day", 0) >= 0.3:
        period = day
    return {"kind": kind, "period": period, "acf": acf}


def seasonal_baseline_flags(
    values: np.ndarray,
    *,
    period: int,
    kind: str,
    k_periods: int = 4,
    scale_window: int = 300,
    threshold: float = 3.0,
) -> np.ndarray:
    """Residual vs the median of the same phase over the last ``k_periods``; clamp on."""
    z = _transform(values, kind)
    hist = z.copy()  # flagged points enter later baselines clamped
    n = len(z)
    flags = np.zeros(n, dtype=bool)
    resid: list[float] = []
    for t in range(n):
        if not np.isfinite(z[t]):
            continue
        lags = [hist[t - j * period] for j in range(1, k_periods + 1) if t - j * period >= 0]
        lags = [v for v in lags if np.isfinite(v)]
        if len(lags) < 2:
            continue
        base = float(np.median(lags))
        r = float(z[t] - base)
        recent = resid[-scale_window:]
        if len(recent) < 48:
            resid.append(r)
            continue
        arr = np.asarray(recent)
        med = float(np.median(arr))
        scale = 1.4826 * float(np.median(np.abs(arr - med)))
        if kind == "sqrt":
            scale = max(scale, 1.0)  # the variance-stabilized Poisson floor
        scale = max(scale, 1e-9)
        dev = (r - med) / scale
        if abs(dev) > threshold:
            flags[t] = True
            r = med + np.sign(dev) * threshold * scale
            hist[t] = base + r
        resid.append(r)
    return flags


# ── label-free key selection + a keyed seasonal baseline ────────────────────

MIN_SAMPLES_PER_COMBO = 8
ACCEPT_GAIN = 0.05  # a key must cut the held-out residual scale by ≥ 5 %


def key_columns(series: ProductSeries) -> dict[str, np.ndarray]:
    rows = [json.loads(x) for x in series.seasonality_data]
    return {k: np.array([r.get(k, -1) for r in rows]) for k in series.keys}


def _codes(cols: dict[str, np.ndarray], keys: list[str], n: int) -> np.ndarray:
    if not keys:
        return np.zeros(n, dtype=np.int64)
    stacked = np.stack([cols[k] for k in keys], axis=1)
    _u, inv = np.unique(stacked, axis=0, return_inverse=True)
    return inv.reshape(-1).astype(np.int64)


def _trailing_level(z: np.ndarray, width: int) -> np.ndarray:
    """Causal median over the previous ``width`` points (seasonal-neutral over a week)."""
    out = np.full(len(z), np.nan)
    for t in range(len(z)):
        lo = max(0, t - width)
        w = z[lo:t]
        w = w[np.isfinite(w)]
        if w.size >= max(8, width // 4):
            out[t] = float(np.median(w))
    return out


class _ComboIndex:
    """Past points of the same key combination, within a lookback, in O(log n)."""

    def __init__(self, codes: np.ndarray) -> None:
        self.codes = codes
        self.by_code: dict[int, np.ndarray] = {}
        order = np.argsort(codes, kind="mergesort")
        sorted_codes = codes[order]
        bounds = np.flatnonzero(np.diff(sorted_codes)) + 1
        for chunk in np.split(order, bounds):
            if chunk.size:
                self.by_code[int(codes[chunk[0]])] = np.sort(chunk)

    def past(self, t: int, lookback: int) -> np.ndarray:
        idx = self.by_code[int(self.codes[t])]
        lo = np.searchsorted(idx, t - lookback, side="left")
        hi = np.searchsorted(idx, t, side="left")
        return idx[lo:hi]


def _lookback(cardinality: int, per_day: int) -> int:
    """Long enough for MIN_SAMPLES_PER_COMBO per combination: 2 weeks to 8 weeks."""
    want = int(MIN_SAMPLES_PER_COMBO * max(1, cardinality) * 1.5)
    return int(np.clip(want, 14 * per_day, 56 * per_day))


def _component_estimates(r: np.ndarray, codes: np.ndarray, lookback: int) -> np.ndarray:
    """Causal per-point median of *r* over past points sharing the key combination.

    0 (no correction) where fewer than MIN_SAMPLES_PER_COMBO such points exist, so a
    combination too fine for the history simply falls back to the coarser model.
    """
    index = _ComboIndex(codes)
    est = np.zeros(len(r))
    for t in range(len(r)):
        past = index.past(t, lookback)
        vals = r[past]
        vals = vals[np.isfinite(vals)]
        if vals.size >= MIN_SAMPLES_PER_COMBO:
            est[t] = float(np.median(vals))
    return est


def _decompose(
    x: np.ndarray, cols: dict[str, np.ndarray], comps: list[list[str]], per_day: int
) -> np.ndarray:
    """Residual of *x* after additive components (each a key conjunction), in order."""
    r = x.copy()
    n = len(x)
    for comp in comps:
        codes = _codes(cols, comp, n)
        card = len(np.unique(codes))
        r = r - _component_estimates(r, codes, _lookback(card, per_day))
    return r


def _robust_scale(r: np.ndarray) -> float:
    r = r[np.isfinite(r)]
    if r.size < 50:
        return float("inf")
    return float(1.4826 * np.median(np.abs(r - np.median(r))))


def select_keys(series: ProductSeries, kind: str) -> tuple[list[list[str]], list[str]]:
    """Greedy, label-free: add a key as a new component or merge it into the last one.

    The head becomes a causal one-week level plus a deviation (log or sqrt space);
    a model is scored by the robust scale of the deviation left after its
    components, on the second half of the head only. A move is kept only when it
    cuts that scale by ACCEPT_GAIN or more.
    """
    end = series.split
    per_day = 86400 // series.step_seconds
    z = _transform(series.values[:end], kind)
    x = z - _trailing_level(z, 7 * per_day)
    cols = {k: v[:end] for k, v in key_columns(series).items()}
    start = end // 2

    def score(comps: list[list[str]]) -> float:
        return _robust_scale(_decompose(x, cols, comps, per_day)[start:])

    comps: list[list[str]] = []
    base = score(comps)
    log = [f"none: {base:.4f}"]
    while True:
        used = {k for c in comps for k in c}
        moves = [comps + [[k]] for k in series.keys if k not in used]
        if comps:
            moves += [comps[:-1] + [comps[-1] + [k]] for k in series.keys if k not in used]
        best, best_m = base, None
        for m in moves:
            sc = score(m)
            log.append(f"{' · '.join('×'.join(c) for c in m)}: {sc:.4f}")
            if sc < best:
                best, best_m = sc, m
        if best_m is None or best > base * (1 - ACCEPT_GAIN):
            break
        comps, base = best_m, best
    return comps, log


def keyed_baseline_flags(
    series: ProductSeries,
    comps: list[list[str]],
    kind: str,
    *,
    threshold: float = 3.0,
    scale_window: int = 300,
    direction: str = "any",
    band: dict[str, np.ndarray] | None = None,
) -> np.ndarray:
    """ŷ = trailing weekly level + the components' same-combination medians; clamp on.

    Pass an empty dict as ``band`` to receive ``lower`` / ``center`` / ``upper``
    arrays in value space (NaN where the point isn't scored yet).

    ``direction`` (``any`` / ``up`` / ``down``) filters which anomalies are flagged;
    every anomaly is still clamped, so the baseline stays protected either way.

    Online and causal: each point's level, component estimates and residuals are
    fixed when the point is processed (from clamped history), exactly as an
    incremental run would see them.
    """
    per_day = 86400 // series.step_seconds
    week = 7 * per_day
    z = _transform(series.values, kind)
    n = len(z)
    hist = z.copy()
    cols = key_columns(series)
    plans = []
    for comp in comps:
        codes = _codes(cols, comp, n)
        plans.append((_ComboIndex(codes), _lookback(len(np.unique(codes)), per_day)))
    # resid_by[c][i]: point i's deviation left before component c (c = 0: after the level)
    resid_by = [np.full(n, np.nan) for _ in range(len(comps) + 1)]
    flags = np.zeros(n, dtype=bool)
    lo_z, mid_z, hi_z = (np.full(n, np.nan) for _ in range(3))
    tail: list[float] = []
    for t in range(n):
        if not np.isfinite(z[t]):
            continue
        w = hist[max(0, t - week) : t]
        w = w[np.isfinite(w)]
        if w.size < max(8, week // 4):
            continue
        level = float(np.median(w))
        ests = []
        for c, (index, lb) in enumerate(plans):
            vals = resid_by[c][index.past(t, lb)]
            vals = vals[np.isfinite(vals)]
            ests.append(float(np.median(vals)) if vals.size >= MIN_SAMPLES_PER_COMBO else 0.0)
        pred = level + sum(ests)
        r = float(z[t] - pred)
        recent = tail[-scale_window:]
        if len(recent) >= 48:
            arr = np.asarray(recent)
            med = float(np.median(arr))
            scale = 1.4826 * float(np.median(np.abs(arr - med)))
            if kind == "sqrt":
                scale = max(scale, 1.0)
            scale = max(scale, 1e-9)
            lo_z[t] = pred + med - threshold * scale
            mid_z[t] = pred + med
            hi_z[t] = pred + med + threshold * scale
            d = (r - med) / scale
            if abs(d) > threshold:
                flags[t] = direction == "any" or (d < 0) == (direction == "down")
                r = med + np.sign(d) * threshold * scale
                hist[t] = pred + r
        tail.append(r)
        dev = float(hist[t] - level)
        for c in range(len(comps) + 1):
            resid_by[c][t] = dev
            if c < len(comps):
                dev -= ests[c]
    if band is not None:
        band.update(
            lower=_untransform(lo_z, kind),
            center=_untransform(mid_z, kind),
            upper=_untransform(hi_z, kind),
        )
    return flags


def _untransform(z: np.ndarray, kind: str) -> np.ndarray:
    if kind == "log":
        return np.exp(z) - 1.0
    if kind == "sqrt":
        return np.clip(z / 2.0, 0, None) ** 2 - 3.0 / 8.0
    return z


def _recipe_keys(series: ProductSeries) -> tuple[np.ndarray, dict]:
    prof = profile(series)
    comps, log = select_keys(series, prof["kind"])
    keys = sorted({k for c in comps for k in c})
    info = {"keys": keys, "components": comps, "kind": prof["kind"], "log": log}
    if comps:
        flags = keyed_baseline_flags(series, comps, prof["kind"])
        return flags, {"picked": "keyed_baseline", **info}
    flags = run_library_detector(series, "autoreg", {"threshold": 3.0}, cols=False)
    return flags, {"picked": "autoreg", **info}


def lib_baseline_params(series: ProductSeries, comps: list[list[str]], kind: str) -> dict:
    """The library's mad in seasonality_mode 'baseline', sized like the recipe."""
    per_day = 86400 // series.step_seconds
    cols = key_columns(series)
    n = len(series.values)
    lookback = max(_lookback(len(np.unique(_codes(cols, c, n))), per_day) for c in comps)
    return {
        "threshold": 3.0,
        "window_size": 7 * per_day,
        "min_samples": 48,
        "min_samples_per_group": MIN_SAMPLES_PER_COMBO,
        "seasonality_components": comps,
        "seasonality_mode": "baseline",
        "seasonality_lookback": int(lookback),
        "transform": "sqrt" if kind == "sqrt" else ("log" if kind == "log" else None),
        "stabilization": "clamp",
    }


def _recipe_keys_lib(series: ProductSeries) -> tuple[np.ndarray, dict]:
    prof = profile(series)
    comps, log = select_keys(series, prof["kind"])
    info = {"keys": sorted({k for c in comps for k in c}), "components": comps, "log": log}
    if not comps:
        flags = run_library_detector(series, "autoreg", {"threshold": 3.0}, cols=False)
        return flags, {"picked": "autoreg", **info}
    params = lib_baseline_params(series, comps, prof["kind"])
    flags = run_library_detector(series, "mad", params, cols=True)
    return flags, {"picked": "mad/baseline", "params": params, **info}


def _v_engine(s: ProductSeries):
    """The library's `--engine profile`, end to end (keys, recipe, calibration), on the head."""
    from detectkit.autotune._types import TuneMode
    from detectkit.autotune.autotuner import run_autotune_engine
    from detectkit.autotune.labels import GroundTruth
    from detectkit.autotune.settings import TuneSettings

    head = _data(s, cols=True, end=s.split)
    n = s.split
    result = run_autotune_engine(
        metric_name=s.name,
        data=head,
        ground_truth=GroundTruth(np.zeros(n, dtype=bool), TuneMode.UNSUPERVISED, 0, 0, 0),
        interval_seconds=s.step_seconds,
        settings=TuneSettings(engine="profile"),
    )
    flags = run_library_detector(
        s, result.chosen_detector_type, dict(result.chosen_detector_params), cols=True
    )
    window = Interval(result.anomaly_window).seconds // s.step_seconds
    rule = Rule(result.consecutive_anomalies or 3, window, result.min_anomaly_share)
    keys = sorted({k for c in (result.chosen_seasonality or []) for k in c})
    return (
        flags,
        rule,
        {
            "keys": keys,
            "type": result.chosen_detector_type,
            "threshold": result.chosen_detector_params.get("threshold"),
        },
    )


def _v_keys_lib(s: ProductSeries):
    flags, info = _recipe_keys_lib(s)
    return flags, DEFAULT_RULE, info


def _v_hand(s: ProductSeries, *, conj: bool = False):
    """A hand config: MAD, a ~2-month window, the true keys (separate groups, or one conjunction)."""
    window = 56 * 86400 // s.step_seconds
    params: dict[str, Any] = {"threshold": 3.0, "window_size": window}
    if s.true_keys:
        params["seasonality_components"] = (
            [list(s.true_keys)] if conj else [[k] for k in s.true_keys]
        )
    flags = run_library_detector(s, "mad", params, cols=True)
    return flags, DEFAULT_RULE, {"keys": list(s.true_keys)}


# ── variants ────────────────────────────────────────────────────────────────

DEFAULT_RULE = Rule(consecutive=3)


def share_rule(series: ProductSeries) -> Rule:
    per_hour = 3600 // series.step_seconds
    return Rule(consecutive=3, window=max(4, 4 * per_hour), share=0.5)


def _autotune(
    series: ProductSeries, *, cols: bool, supervised: bool, window: int | None = None
) -> tuple[np.ndarray, Rule, dict]:
    head = _data(series, cols=cols, end=series.split)
    labels = IncidentLabels([], [])
    if supervised:
        fmt = "%Y-%m-%d %H:%M:%S"
        ts = series.timestamps
        spans = [s for s in _segments(series.y_true) if s[1] <= series.split]
        incidents = [
            {
                "start": ts[s].astype(datetime).strftime(fmt),
                "end": ts[e - 1].astype(datetime).strftime(fmt),
            }
            for s, e in spans
        ]
        labels = parse_incident_labels(
            {"incidents": incidents}, interval_seconds=series.step_seconds
        )
    result = autotune_from_data(
        metric_name=series.name,
        data=head,
        labels=labels,
        interval_seconds=series.step_seconds,
        autotune_cfg=(
            AutoTuneConfig(fixed_params={"window_size": window}) if window else AutoTuneConfig()
        ),
    )
    params = dict(result.chosen_detector_params)
    flags = run_library_detector(series, result.chosen_detector_type, params, cols=cols)
    win = share = None
    if result.anomaly_window and result.min_anomaly_share:
        win = max(1, Interval(result.anomaly_window).seconds // series.step_seconds)
        share = float(result.min_anomaly_share)
    rule = Rule(result.consecutive_anomalies or 3, win, share)
    info = {
        "type": result.chosen_detector_type,
        "params": {k: v for k, v in params.items() if k != "seasonality_components"},
        "seasonality": params.get("seasonality_components"),
        "keys": sorted(
            {
                c
                for comp in (params.get("seasonality_components") or [])
                for c in ([comp] if isinstance(comp, str) else comp)
            }
        ),
        "rule": asdict(rule),
        "mode": result.mode,
    }
    return flags, rule, info


def _recipe_acf(series: ProductSeries) -> tuple[np.ndarray, dict]:
    prof = profile(series)
    if prof["period"]:
        flags = seasonal_baseline_flags(series.values, period=prof["period"], kind=prof["kind"])
        return flags, {"picked": "seasonal_baseline", **prof}
    flags = run_library_detector(series, "autoreg", {"threshold": 3.0}, cols=False)
    return flags, {"picked": "autoreg", **prof}


Variant = Callable[[ProductSeries], tuple[np.ndarray, Rule, dict]]


def _v_default(s: ProductSeries):
    return run_library_detector(s, "mad", {}, cols=False), DEFAULT_RULE, {}


def _v_template(s: ProductSeries):
    day = 86400 // s.step_seconds
    params = {"threshold": 3.0, "window_size": day, "min_samples": min(30, day)}
    return run_library_detector(s, "mad", params, cols=False), DEFAULT_RULE, params


def _v_autoreg(s: ProductSeries):
    return run_library_detector(s, "autoreg", {"threshold": 3.0}, cols=False), DEFAULT_RULE, {}


def _v_acf(s: ProductSeries):
    flags, info = _recipe_acf(s)
    return flags, DEFAULT_RULE, info


def _v_keys(s: ProductSeries):
    flags, info = _recipe_keys(s)
    return flags, DEFAULT_RULE, info


def _with_share(v: Variant) -> Variant:
    def run(s: ProductSeries):
        flags, _rule, info = v(s)
        return flags, share_rule(s), info

    return run


VARIANTS: dict[str, Variant] = {
    "default_mad": _v_default,
    "template_mad": _v_template,
    "autotune_unsup": lambda s: _autotune(s, cols=True, supervised=False),
    "autotune_unsup_nocols": lambda s: _autotune(s, cols=False, supervised=False),
    "autotune_sup": lambda s: _autotune(s, cols=True, supervised=True),
    "autotune_unsup_win2m": lambda s: _autotune(
        s, cols=True, supervised=False, window=56 * 86400 // s.step_seconds
    ),
    "hand_mad_2m": _v_hand,
    "hand_mad_2m_share": _with_share(_v_hand),
    "hand_mad_2m_conj": lambda s: _v_hand(s, conj=True),
    "hand_mad_2m_conj_share": _with_share(lambda s: _v_hand(s, conj=True)),
    "recipe_autoreg": _v_autoreg,
    "recipe_autoreg_share": _with_share(_v_autoreg),
    "recipe_acf_share": _with_share(_v_acf),
    "recipe_keys": _v_keys,
    "recipe_keys_share": _with_share(_v_keys),
    "recipe_keys_lib_share": _with_share(_v_keys_lib),
    "engine_profile": _v_engine,
}


# ── run + report ────────────────────────────────────────────────────────────


def run(series_list: list[ProductSeries], variants: list[str]) -> list[dict[str, Any]]:
    rows = []
    for s in series_list:
        for name in variants:
            t0 = time.perf_counter()
            try:
                flags, rule, info = VARIANTS[name](s)
                alerts = simulate_alerts(flags, rule)
                sc = score_alerts(s, alerts)
                err = None
            except Exception as exc:  # noqa: BLE001 - one failure must not end the audit
                sc, info, err = None, {}, f"{type(exc).__name__}: {exc}"
            secs = time.perf_counter() - t0
            rows.append(
                {
                    "series": s.name,
                    "family": s.family,
                    "true_keys": None if s.family.startswith("nab/") else list(s.true_keys),
                    "variant": name,
                    "seconds": round(secs, 2),
                    "error": err,
                    "info": info,
                    **(
                        {
                            "incidents": sc.incidents,
                            "caught": sc.caught,
                            "alerts": sc.alerts,
                            "false_alerts": sc.false_alerts,
                            "eval_weeks": round(sc.eval_weeks, 2),
                            "latency_hours": sc.latency_hours,
                        }
                        if sc
                        else {}
                    ),
                }
            )
            logging.info(
                "%-26s %-22s %5.1fs %s",
                s.name,
                name,
                secs,
                err or f"caught {sc.caught}/{sc.incidents} false {sc.false_alerts}",  # type: ignore[union-attr]
            )
    return rows


def _agg(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    ok = [r for r in rows if not r["error"]]
    inc = sum(r["incidents"] for r in ok)
    caught = sum(r["caught"] for r in ok)
    alerts = sum(r["alerts"] for r in ok)
    false = sum(r["false_alerts"] for r in ok)
    weeks = sum(r["eval_weeks"] for r in ok)
    lat = [x for r in ok for x in r["latency_hours"]]
    recall = caught / inc if inc else None
    precision = (alerts - false) / alerts if alerts else None
    f1 = (
        2 * recall * precision / (recall + precision)
        if recall is not None and precision is not None and recall + precision > 0
        else None
    )
    return {
        "recall": recall,
        "precision": precision,
        "f1": f1,
        "fa_per_week": false / weeks if weeks else None,
        "median_latency_h": float(np.median(lat)) if lat else None,
        "seconds_per_series": float(np.mean([r["seconds"] for r in rows])) if rows else None,
        "errors": len(rows) - len(ok),
    }


def _fmt(v: float | None, pct: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v * 100:.0f}%" if pct else f"{v:.2f}"


def report(rows: list[dict[str, Any]], variants: list[str]) -> str:
    out = ["# Autotune audit", ""]
    out.append(
        "| variant | recall | precision | F1 | false alerts / week | median latency (h) | s / series |"
    )
    out.append("|---|---|---|---|---|---|---|")
    by_v = defaultdict(list)
    for r in rows:
        by_v[r["variant"]].append(r)
    for v in variants:
        a = _agg(by_v[v])
        out.append(
            f"| {v} | {_fmt(a['recall'], True)} | {_fmt(a['precision'], True)} | "
            f"{_fmt(a['f1'])} | {_fmt(a['fa_per_week'])} | {_fmt(a['median_latency_h'])} | "
            f"{_fmt(a['seconds_per_series'])} |"
        )
    families = sorted({r["family"] for r in rows})
    out += ["", "## By family: recall / false alerts per week", ""]
    out.append("| variant | " + " | ".join(families) + " |")
    out.append("|---|" + "---|" * len(families))
    for v in variants:
        cells = []
        for fam in families:
            a = _agg([r for r in by_v[v] if r["family"] == fam])
            cells.append(f"{_fmt(a['recall'], True)} / {_fmt(a['fa_per_week'])}")
        out.append(f"| {v} | " + " | ".join(cells) + " |")
    keyed = [v for v in variants if any("keys" in r["info"] for r in by_v[v])]
    if keyed and any(r.get("true_keys") is not None for r in rows):
        out += ["", "## Seasonal keys chosen (vs the keys that drive the series)", ""]
        out.append("| variant | exact | missed a real key | took a useless key |")
        out.append("|---|---|---|---|")
        for v in keyed:
            rs = [r for r in by_v[v] if not r["error"] and r.get("true_keys") is not None]
            if not rs:
                continue
            exact = sum(set(r["info"]["keys"]) == set(r["true_keys"]) for r in rs)
            missed = sum(bool(set(r["true_keys"]) - set(r["info"]["keys"])) for r in rs)
            extra = sum(bool(set(r["info"]["keys"]) - set(r["true_keys"])) for r in rs)
            out.append(f"| {v} | {exact}/{len(rs)} | {missed}/{len(rs)} | {extra}/{len(rs)} |")
    errors = [r for r in rows if r["error"]]
    if errors:
        out += ["", "## Errors", ""]
        out += [f"- {r['series']} · {r['variant']}: {r['error']}" for r in errors]
    return "\n".join(out) + "\n"


def load_nab_as_product(max_series: int | None = None) -> list[ProductSeries]:
    """NAB series in the audit's shape: grid step, hour / day_of_week keys, a 60/40 split."""
    from benchmarks.datasets import load_nab
    from benchmarks.product_synth import _season_keys

    out = []
    for ls in load_nab(Path(__file__).parent / "data" / "nab", max_series=max_series):
        ts = ls.timestamps.astype("datetime64[ms]")
        if len(ts) < 500:
            continue
        step = int(np.median(np.diff(ts).astype(np.int64)) // 1000)
        if step <= 0 or 3600 % step and step % 3600:
            continue
        _h, _d, sdata = _season_keys(ts)
        out.append(
            ProductSeries(
                name=ls.name,
                family="nab/" + ls.name.split("/")[0],
                step_seconds=step,
                timestamps=ts,
                values=ls.values,
                y_true=ls.y_true,
                seasonality_data=sdata,
                has_rhythm=False,
            )
        )
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m benchmarks.autotune_audit")
    p.add_argument("--variants", default=",".join(VARIANTS))
    p.add_argument("--per-family", type=int, default=3)
    p.add_argument("--seed", type=int, default=11)
    p.add_argument("--no-10min", action="store_true")
    p.add_argument("--families", default="")
    p.add_argument("--dataset", choices=("product", "nab"), default="product")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("detectkit").setLevel(logging.ERROR)
    variants = [v for v in args.variants.split(",") if v]
    if args.dataset == "nab":
        series = load_nab_as_product()
    else:
        series = load_product(
            seed=args.seed, per_family=args.per_family, include_10min=not args.no_10min
        )
    if args.families:
        keep = set(args.families.split(","))
        series = [s for s in series if s.family in keep]
    rows = run(series, variants)
    md = report(rows, variants)
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    (RESULTS_DIR / f"{stamp}-autotune-audit.md").write_text(md)
    (RESULTS_DIR / f"{stamp}-autotune-audit.json").write_text(
        json.dumps(rows, indent=1, default=str)
    )
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

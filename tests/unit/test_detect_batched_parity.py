"""The batched detect() path returns exactly what the per-point loop returns.

``_windowed_fast.py`` / ``_baseline_fast.py`` replace the per-point loops of the
windowed detectors with row-wise statistics over blocks of windows. They must
change nothing: every result — flag, bounds, metadata, key order — is compared
with ``==`` (via ``repr``), never approximately, against the reference loop
(``DTK_DETECT_LOOP=1``) over a randomized matrix of configurations.
"""

from __future__ import annotations

import json
from itertools import product

import numpy as np
import pytest

from detectkit.detectors.factory import DetectorFactory
from detectkit.detectors.statistical._rowstats import (
    rowwise_ess,
    rowwise_mean_std,
    rowwise_percentiles,
)
from detectkit.detectors.statistical.mad import MADDetector
from detectkit.utils.stats import (
    effective_sample_size,
    weighted_mean,
    weighted_percentile,
    weighted_std,
)


def _series(n: int, seed: int, gaps: bool = True, flat: bool = False) -> dict:
    rng = np.random.default_rng(seed)
    idx = np.arange(n)
    hour = (idx // 2) % 24
    dow = (idx // 48) % 7
    base = 100 * (1 + 0.5 * np.sin(2 * np.pi * hour / 24)) * (1 + 0.3 * (dow >= 5))
    value = rng.poisson(base).astype(float) + 0.25 * idx / n * 100
    if flat:
        value = np.round(value / 50) * 50  # many ties, zero spreads
    value[rng.choice(n, max(3, n // 100), replace=False)] *= 3  # spikes
    if gaps:
        for start in rng.choice(n - 30, 4, replace=False):
            value[start : start + int(rng.integers(1, 25))] = np.nan
    payload = []
    for i, (h, d) in enumerate(zip(hour, dow)):
        if gaps and i % 97 == 5:
            payload.append("{}")  # a point without features
        else:
            payload.append(json.dumps({"hour": int(h), "dow": int(d)}))
    return {
        "timestamp": np.datetime64("2026-01-01T00:00") + idx * np.timedelta64(30, "m"),
        "value": value,
        "seasonality_data": np.array(payload, dtype=object),
        "seasonality_columns": ["hour", "dow"],
    }


def _canon(result) -> tuple:
    return (
        str(result.timestamp),
        repr(float(result.value)),
        repr(float(result.processed_value)),
        result.is_anomaly,
        repr(result.confidence_lower),
        repr(result.confidence_upper),
        repr(result.detection_metadata),
    )


def _both(monkeypatch, detector_type: str, params: dict, data: dict) -> tuple[list, list]:
    monkeypatch.setenv("DTK_DETECT_LOOP", "1")
    loop = DetectorFactory.create(detector_type, params).detect(data)
    monkeypatch.setenv("DTK_DETECT_LOOP", "0")
    detector = DetectorFactory.create(detector_type, params)
    assert detector._use_fast_path(np.zeros(1))
    fast = detector.detect(data)
    return [_canon(r) for r in loop], [_canon(r) for r in fast]


# ---------------------------------------------------------------------------
# Row-wise statistics == the 1-D helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("weighted", [False, True])
def test_rowwise_statistics_match_1d_helpers_exactly(weighted: bool) -> None:
    rng = np.random.default_rng(7)
    for trial in range(150):
        k, width = int(rng.integers(1, 9)), int(rng.integers(1, 80))
        values = rng.normal(size=(k, width)) * 10.0 ** int(rng.integers(-3, 7))
        if trial % 3 == 0:
            values = np.round(values)  # ties
        mask = rng.random((k, width)) < rng.uniform(0.2, 1.0)
        mask[: k // 2] = mask[0]  # equal counts → batched groups
        if trial % 4 == 1:
            mask[:] = True  # full rows: shared weight vector, no compaction
        column = 0.5 ** rng.uniform(0.01, 30, size=width) if weighted else None
        q25, q50, q75 = rowwise_percentiles(values, column, mask, (25.0, 50.0, 75.0))
        mean, std = rowwise_mean_std(values, column, mask, ddof=1)
        ess = rowwise_ess(column, mask)
        for r in range(k):
            members = values[r][mask[r]]
            if members.size == 0:
                assert np.isnan(q50[r])
                continue
            w = np.ones(members.size) if column is None else column[mask[r]]
            for got, pct in ((q25, 25), (q50, 50), (q75, 75)):
                assert repr(float(got[r])) == repr(weighted_percentile(members, w, pct))
            m = weighted_mean(members, w)
            assert repr(float(mean[r])) == repr(m)
            assert repr(float(std[r])) == repr(weighted_std(members, w, center=m, ddof=1))
            assert repr(float(ess[r])) == repr(effective_sample_size(w))


# ---------------------------------------------------------------------------
# Multiplier mode
# ---------------------------------------------------------------------------

_AXES = {
    "detector_type": ["mad", "zscore", "iqr"],
    "window_weights": [None, "exponential", "linear"],
    "detrend": [None, "linear"],
    "seasonality_components": [None, ["hour"], [["hour", "dow"]], ["hour", "dow"]],
    "stabilization": [None, "clamp"],
    "input_type": ["values", "changes"],
    "transform": [None, "log"],
}


def _sampled_cases(count: int, seed: int) -> list[tuple]:
    every = list(product(*_AXES.values()))
    rng = np.random.default_rng(seed)
    picked = rng.choice(len(every), size=count, replace=False)
    return [every[i] for i in sorted(picked)]


@pytest.mark.parametrize("case", _sampled_cases(48, seed=3))
def test_multiplier_mode_matches_loop(monkeypatch, case: tuple) -> None:
    params = dict(zip(_AXES, case))
    detector_type = params.pop("detector_type")
    if params["transform"] and params["input_type"] == "changes":
        params["transform"] = None  # rejected combination
    params.update(window_size=144, min_samples=20, min_samples_per_group=4)
    data = _series(900, seed=len(repr(case)))
    loop, fast = _both(monkeypatch, detector_type, params, data)
    assert fast == loop


@pytest.mark.parametrize(
    "params",
    [
        {"window_size": 60, "min_samples": 5, "half_life": "6h", "window_weights": "exponential"},
        {"window_size": 300, "min_samples": 30, "smoothing": "ema", "input_type": "log_changes"},
        {"window_size": 48, "min_samples": 4, "smoothing": "sma", "smoothing_window": 3},
        {"window_size": 500, "min_samples": 30, "seasonality_components": [["hour", "dow"]]},
        {"window_size": 30, "min_samples": 30, "stabilization": "clamp", "threshold": 1.0},
    ],
)
@pytest.mark.parametrize("detector_type", ["mad", "zscore", "iqr"])
def test_multiplier_edge_configs_match_loop(monkeypatch, detector_type, params) -> None:
    params = dict(params)
    if detector_type == "iqr":
        params["min_samples"] = max(params["min_samples"], 4)
    for flat in (False, True):
        loop, fast = _both(monkeypatch, detector_type, params, _series(700, seed=11, flat=flat))
        assert fast == loop


def test_short_series_and_all_missing_match_loop(monkeypatch) -> None:
    data = _series(40, seed=2, gaps=False)
    loop, fast = _both(monkeypatch, "mad", {"window_size": 100, "min_samples": 10}, data)
    assert fast == loop
    data["value"] = np.full(40, np.nan)
    loop, fast = _both(monkeypatch, "zscore", {"window_size": 10, "min_samples": 3}, data)
    assert fast == loop


# ---------------------------------------------------------------------------
# Baseline mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"stabilization": "clamp"},
        {"stabilization": "clamp", "transform": "log"},
        {"transform": "sqrt", "window_weights": "exponential"},
        {"detrend": "linear", "stabilization": "clamp"},
        {"seasonality_components": ["hour", "dow"], "stabilization": "clamp"},
        {"seasonality_components": [["hour", "dow"]], "seasonality_lookback": 2000},
        {"threshold": 1.5, "stabilization": "clamp"},  # many flags → many clamp restarts
    ],
)
@pytest.mark.parametrize("detector_type", ["mad", "zscore", "iqr"])
def test_baseline_mode_matches_loop(monkeypatch, detector_type, extra) -> None:
    params = {
        "window_size": 336,
        "min_samples": 30,
        "min_samples_per_group": 4,
        "seasonality_components": ["hour"],
        "seasonality_mode": "baseline",
        "seasonality_lookback": 1000,
        **extra,
    }
    loop, fast = _both(monkeypatch, detector_type, params, _series(1200, seed=5))
    assert fast == loop


# ---------------------------------------------------------------------------
# Fallbacks
# ---------------------------------------------------------------------------


def test_subclass_with_own_statistics_falls_back_to_loop() -> None:
    class Custom(MADDetector):
        def _compute_stats(self, values, weights):
            return {"median": float(np.mean(values)), "mad": float(np.std(values))}

    assert MADDetector()._batch_supported()
    assert not Custom()._batch_supported()


def test_infinite_values_use_the_loop(monkeypatch) -> None:
    data = _series(300, seed=4, gaps=False)
    data["value"][150] = np.inf
    detector = MADDetector(window_size=50, min_samples=10)
    assert not detector._use_fast_path(data["value"])
    loop, fast = _both(monkeypatch, "mad", {"window_size": 50, "min_samples": 10}, data)
    assert fast == loop


def test_nan_seasonality_key_falls_back_to_loop(monkeypatch) -> None:
    data = _series(300, seed=6, gaps=False)
    payload = list(data["seasonality_data"])
    payload[100] = json.dumps({"hour": float("nan"), "dow": 1})
    data["seasonality_data"] = np.array(payload, dtype=object)
    params = {"window_size": 100, "min_samples": 10, "seasonality_components": ["hour"]}
    loop, fast = _both(monkeypatch, "mad", params, data)
    assert fast == loop


# ---------------------------------------------------------------------------
# score_from: context points the detect step strips anyway
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("loop", ["0", "1"])
@pytest.mark.parametrize(
    "params",
    [
        {"window_size": 200, "min_samples": 20},
        {
            "window_size": 200,
            "min_samples": 20,
            "window_weights": "exponential",
            "seasonality_components": ["hour"],
            "min_samples_per_group": 4,
        },
        {"window_size": 200, "min_samples": 20, "stabilization": "clamp"},
        {
            "window_size": 200,
            "min_samples": 20,
            "seasonality_components": ["hour"],
            "seasonality_mode": "baseline",
            "seasonality_lookback": 600,
            "min_samples_per_group": 4,
        },
        {
            "window_size": 200,
            "min_samples": 20,
            "seasonality_components": ["hour"],
            "seasonality_mode": "baseline",
            "seasonality_lookback": 600,
            "min_samples_per_group": 4,
            "stabilization": "clamp",
        },
    ],
)
def test_score_from_skips_context_without_changing_scored_points(monkeypatch, loop, params):
    monkeypatch.setenv("DTK_DETECT_LOOP", loop)
    data = _series(900, seed=9)
    full = [_canon(r) for r in MADDetector(**params).detect(data)]
    cut = data["timestamp"][700]
    partial = MADDetector(**params).detect({**data, "score_from": cut})
    kept = [_canon(r) for r in partial if np.datetime64(r.timestamp, "ms") >= cut]
    assert kept == full[700:]
    if params.get("stabilization"):
        assert len(partial) == len(full)  # flags drive the history: all scored
    else:
        assert len(partial) == 200  # only the points from score_from on


# ---------------------------------------------------------------------------
# Dense flags under clamp: the points after a clamp take the loop's own step
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("detector_type", ["mad", "zscore", "iqr"])
@pytest.mark.parametrize(
    "params",
    [
        {"window_size": 200, "min_samples": 20, "threshold": 0.3},
        {
            "window_size": 200,
            "min_samples": 20,
            "threshold": 0.5,
            "window_weights": "exponential",
            "seasonality_components": ["hour", "dow"],
            "min_samples_per_group": 4,
        },
        {
            "window_size": 200,
            "min_samples": 20,
            "threshold": 0.5,
            "seasonality_components": ["hour"],
            "seasonality_mode": "baseline",
            "seasonality_lookback": 600,
            "min_samples_per_group": 4,
        },
    ],
)
def test_dense_clamp_flags_match_loop(monkeypatch, detector_type, params) -> None:
    params = {**params, "stabilization": "clamp"}
    loop, fast = _both(monkeypatch, detector_type, params, _series(900, seed=13))
    assert fast == loop
    assert sum(r[3] for r in loop) > 100  # long flagged runs: stepping and blocks alternate


# ---------------------------------------------------------------------------
# autoreg (_autoreg_fast.py)
# ---------------------------------------------------------------------------


def _ar_both(monkeypatch, params: dict, data: dict) -> tuple[list, list]:
    monkeypatch.setenv("DTK_DETECT_LOOP", "1")
    loop = DetectorFactory.create("autoreg", params).detect(data)
    monkeypatch.setenv("DTK_DETECT_LOOP", "0")
    fast = DetectorFactory.create("autoreg", params).detect(data)
    return [_canon(r) for r in loop], [_canon(r) for r in fast]


_AR_AXES = {
    "lags": [1, 3, 8],
    "window_size": [12, 60, 240],
    "threshold": [1.0, 3.0],
    "stabilization": ["clamp", None],
    "input_type": ["values", "changes", "log_changes"],
}


def _ar_cases(count: int, seed: int) -> list[dict]:
    every = [dict(zip(_AR_AXES, c)) for c in product(*_AR_AXES.values())]
    every = [c for c in every if c["lags"] + 2 <= c["window_size"]]
    rng = np.random.default_rng(seed)
    return [every[i] for i in sorted(rng.choice(len(every), size=count, replace=False))]


@pytest.mark.parametrize("params", _ar_cases(30, seed=21))
def test_autoreg_matches_loop(monkeypatch, params: dict) -> None:
    params = {**params, "min_samples": min(params["window_size"], params["lags"] + 10)}
    data = _series(700, seed=params["lags"] * 7 + params["window_size"])
    loop, fast = _ar_both(monkeypatch, params, data)
    assert fast == loop


@pytest.mark.parametrize(
    "series",
    ["flat", "huge", "inf", "constant", "short", "missing", "dense_flags"],
)
def test_autoreg_edge_series_match_loop(monkeypatch, series: str) -> None:
    data = _series(600, seed=17, flat=series == "flat")
    params: dict = {"lags": 4, "window_size": 80, "min_samples": 20}
    if series == "huge":
        data["value"] = data["value"] + 1e9  # the conditioning case (ALGORITHM_VERSION 2)
    elif series == "inf":
        data["value"][[100, 101, 350]] = np.inf
    elif series == "constant":
        data["value"] = np.where(np.isnan(data["value"]), np.nan, 42.0)
    elif series == "short":
        data = {k: (v[:60] if isinstance(v, np.ndarray) else v) for k, v in data.items()}
    elif series == "missing":
        data["value"] = np.full(600, np.nan)
    elif series == "dense_flags":
        params["threshold"] = 0.4
    for stabilization in ("clamp", None):
        loop, fast = _ar_both(monkeypatch, {**params, "stabilization": stabilization}, data)
        assert fast == loop


def test_autoreg_singular_block_uses_the_loop_step(monkeypatch) -> None:
    from detectkit.detectors.statistical._autoreg_fast import FastAutoregMixin

    monkeypatch.setattr(FastAutoregMixin, "_fit_rows", staticmethod(lambda *a: None))
    loop, fast = _ar_both(monkeypatch, {"lags": 3, "window_size": 60}, _series(400, seed=3))
    assert fast == loop


@pytest.mark.parametrize("loop", ["0", "1"])
@pytest.mark.parametrize("stabilization", ["clamp", None])
def test_autoreg_score_from_skips_context_only_without_clamp(monkeypatch, loop, stabilization):
    monkeypatch.setenv("DTK_DETECT_LOOP", loop)
    params = {"lags": 3, "window_size": 100, "stabilization": stabilization}
    data = _series(900, seed=9)
    full = [_canon(r) for r in DetectorFactory.create("autoreg", params).detect(data)]
    cut = data["timestamp"][700]
    partial = DetectorFactory.create("autoreg", params).detect({**data, "score_from": cut})
    kept = [_canon(r) for r in partial if np.datetime64(r.timestamp, "ms") >= cut]
    assert kept == full[700:]
    assert len(partial) == (900 if stabilization else 200)

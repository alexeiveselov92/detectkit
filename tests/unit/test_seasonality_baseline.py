"""Tests for ``seasonality_mode: baseline`` and ``transform`` in the windowed detectors."""

from __future__ import annotations

import json

import numpy as np
import pytest

from detectkit.detectors.factory import DetectorFactory
from detectkit.detectors.statistical.iqr import IQRDetector
from detectkit.detectors.statistical.mad import MADDetector
from detectkit.detectors.statistical.zscore import ZScoreDetector

HOUR_MS = 3_600_000


def _series(days: int = 42, *, seed: int = 3, drop: tuple[int, int] | None = None):
    """Hourly: an hour-of-day curve × a 3-valued cycle key, multiplicative noise."""
    rng = np.random.default_rng(seed)
    n = days * 24
    ts = (np.datetime64("2026-03-02T00:00:00", "ms") + np.arange(n) * HOUR_MS).astype(
        "datetime64[ms]"
    )
    hour = np.arange(n) % 24
    cycle = (np.arange(n) // 24) % 3 + 1
    curve = 0.55 - 0.45 * np.cos(2 * np.pi * (hour / 24 - 0.08))
    effect = np.array([0, 1.0, 1.45, 0.65])[cycle]
    values = 1000 * np.clip(curve, 0.08, None) * effect * np.exp(rng.normal(0, 0.05, n))
    if drop:
        values[drop[0] : drop[1]] *= 0.55
    sdata = np.array(
        [
            json.dumps({"hour": int(h), "cycle_day": int(c)})
            for h, c in zip(hour, cycle, strict=True)
        ],
        dtype=object,
    )
    return {
        "timestamp": ts,
        "value": values,
        "seasonality_data": sdata,
        "seasonality_columns": ["hour", "cycle_day"],
    }


BASE = {
    "threshold": 3.0,
    "window_size": 168,
    "min_samples": 48,
    "min_samples_per_group": 8,
    "seasonality_components": [["hour", "cycle_day"]],
    "seasonality_mode": "baseline",
    "seasonality_lookback": 720,
    "transform": "log",
    "stabilization": "clamp",
}


# ── identity and validation ─────────────────────────────────────────────────


@pytest.mark.parametrize("cls", [MADDetector, ZScoreDetector, IQRDetector])
def test_defaults_keep_existing_detector_ids(cls) -> None:
    assert cls().get_detector_id() == cls(seasonality_mode="multiplier").get_detector_id()
    assert cls().get_detector_id() == cls(transform=None).get_detector_id()
    assert cls().get_detector_id() != cls(transform="log").get_detector_id()
    params = {"seasonality_components": ["hour"]}
    assert (
        cls(**params).get_detector_id()
        != cls(**params, seasonality_mode="baseline").get_detector_id()
    )


def test_validation() -> None:
    with pytest.raises(ValueError, match="needs seasonality_components"):
        MADDetector(seasonality_mode="baseline")
    with pytest.raises(ValueError, match="only to seasonality_mode 'baseline'"):
        MADDetector(seasonality_lookback=500)
    with pytest.raises(ValueError, match="Unknown seasonality_mode"):
        MADDetector(seasonality_mode="additive")
    with pytest.raises(ValueError, match="positive int"):
        MADDetector(
            seasonality_components=["hour"], seasonality_mode="baseline", seasonality_lookback=0
        )
    with pytest.raises(ValueError, match="Unknown transform"):
        MADDetector(transform="boxcox")
    with pytest.raises(ValueError, match="non-negative input"):
        MADDetector(transform="log", input_type="changes")
    DetectorFactory.create("mad", dict(BASE))  # the factory passes the new params through


def test_context_size_covers_the_lookback() -> None:
    base = MADDetector(**{**BASE, "stabilization": None})
    assert base.get_context_size() == 168 + 720
    clamped = MADDetector(**BASE)
    assert clamped.get_context_size() == 168 + 720 + 168 + 720
    default_lookback = MADDetector(
        seasonality_components=["hour"], seasonality_mode="baseline", window_size=100
    )
    assert default_lookback.get_context_size() == 100 + 400


# ── behavior ────────────────────────────────────────────────────────────────


def _flags(results) -> np.ndarray:
    return np.array([bool(r.is_anomaly) for r in results])


def test_baseline_catches_a_drop_that_separate_multipliers_miss() -> None:
    drop = (35 * 24 + 10, 35 * 24 + 15)  # 5 hours at 55 %, in week 6
    data = _series(drop=drop)
    baseline = _flags(MADDetector(**BASE).detect(data))
    assert baseline[drop[0] : drop[1]].sum() >= 3
    clean = np.ones(len(baseline), dtype=bool)
    clean[drop[0] - 2 : drop[1] + 24] = False
    clean[: 30 * 24] = False  # warm-up
    assert baseline[clean].mean() < 0.01  # quiet elsewhere

    separate = _flags(
        MADDetector(
            threshold=3.0,
            window_size=1344,
            seasonality_components=[["hour"], ["cycle_day"]],
        ).detect(data)
    )
    assert separate[drop[0] : drop[1]].sum() == 0  # the C-002 failure, for contrast


def test_bounds_are_in_original_units_and_offsets_are_reported() -> None:
    data = _series()
    results = MADDetector(**BASE).detect(data)
    scored = [r for r in results if r.confidence_lower is not None]
    assert len(scored) > 200
    inside = [r.confidence_lower <= r.value <= r.confidence_upper for r in scored]
    assert np.mean(inside) > 0.97
    meta = scored[-1].detection_metadata
    assert meta["seasonality_mode"] == "baseline" and meta["transform"] == "log"
    assert meta["seasonal_offsets"][0]["group"] == ["hour", "cycle_day"]
    assert meta["seasonal_offsets"][0]["samples"] >= 8


def test_incremental_run_reproduces_a_continuous_one() -> None:
    data = _series(days=100, drop=(90 * 24, 90 * 24 + 6))
    det = MADDetector(**BASE)
    full = det.detect(data)
    start = 90 * 24 - 50  # score the tail only, with exactly the context the step loads
    ctx = det.get_context_size()
    assert start >= ctx
    sl = slice(start - ctx, None)
    part = MADDetector(**BASE).detect(
        {k: (v[sl] if k != "seasonality_columns" else v) for k, v in data.items()}
    )
    tail_full, tail_part = full[start:], part[ctx:]
    assert [r.is_anomaly for r in tail_full] == [r.is_anomaly for r in tail_part]
    assert np.allclose(
        [r.confidence_lower for r in tail_full], [r.confidence_lower for r in tail_part]
    )


def test_missing_keys_and_values_degrade_gracefully() -> None:
    data = _series(days=21)
    data["seasonality_data"] = data["seasonality_data"].copy()
    data["seasonality_data"][-30:] = "{}"  # keys missing at the end → no offset
    data["value"] = data["value"].copy()
    data["value"][-5] = np.nan
    data["value"][-3] = -1.0  # outside log's domain
    results = MADDetector(**{**BASE, "seasonality_lookback": 300}).detect(data)
    assert results[-5].detection_metadata["reason"] == "missing_data"
    assert results[-3].detection_metadata["reason"] == "outside_transform"
    last = results[-1].detection_metadata
    assert last["seasonal_offsets"][0]["reason"] == "insufficient_group_data"


@pytest.mark.parametrize("cls", [ZScoreDetector, IQRDetector])
def test_every_windowed_detector_gets_the_mode(cls) -> None:
    drop = (35 * 24 + 10, 35 * 24 + 15)
    params = {**BASE, "threshold": 3.0 if cls is ZScoreDetector else 2.0}
    flags = _flags(cls(**params).detect(_series(drop=drop)))
    assert flags[drop[0] : drop[1]].sum() >= 2


def test_transform_in_multiplier_mode_keeps_bounds_in_original_units() -> None:
    rng = np.random.default_rng(1)
    n = 500
    values = rng.poisson(6, n).astype(float)
    data = {
        "timestamp": np.datetime64("2026-03-02", "ms") + np.arange(n) * HOUR_MS,
        "value": values,
        "seasonality_data": np.array(["{}"] * n, dtype=object),
        "seasonality_columns": [],
    }
    results = MADDetector(transform="sqrt", window_size=100).detect(data)
    scored = [r for r in results if r.confidence_lower is not None]
    assert all(r.confidence_lower < 6 < r.confidence_upper for r in scored[-50:])

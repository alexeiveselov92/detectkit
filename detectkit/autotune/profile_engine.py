"""The ``profile`` autotune engine (RFC 0003): built for metrics with no labels.

Instead of a cross-validated grid search it runs four deterministic steps, each
recorded in the decision log:

1. **Profile.** The value type gives a variance-stabilizing transform: ``sqrt``
   for small counts, ``log`` for non-negative values.
2. **Keys.** The seasonal keys are chosen label-free
   (:mod:`detectkit.autotune.key_select`).
3. **Recipe.** Metrics with keys get a windowed MAD in
   ``seasonality_mode: baseline``: a one-week level, the profile over a
   sufficiency-sized lookback, clamp on. Metrics with no keys get ``autoreg``.
   Every recipe carries the alert rule ``consecutive 3`` OR "≥ 50 % of the last
   ~4 hours".
4. **Calibrate.** The detector is replayed over the history for each threshold
   in the grid, and alerts are counted with the alert rule. With no labels, an
   alert that survives the highest threshold is a strong deviation, likely real,
   and not something to tune away. Only the **excess** counts against the
   budget: the alerts a lower threshold adds on top of those. Without labels the
   engine takes the lowest threshold whose excess is within
   ``alert_budget_per_week``. With labels it takes, among those thresholds, the
   one with the best alert-level event F1. Labels never choose the model.

It returns the same :class:`AutoTuneResult` as the search engine, so emitting,
persisting, ``dtk tune`` and the hosted ``run_autotune`` work unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from detectkit.autotune._base import AutoTuneError
from detectkit.autotune._types import TuneMode
from detectkit.autotune.alert_sim import AlertRule, alert_event_f1, simulate_alerts
from detectkit.autotune.key_select import MIN_SAMPLES_PER_COMBO, select_keys, value_transform
from detectkit.autotune.labels import GroundTruth
from detectkit.autotune.result import AutoTuneResult
from detectkit.autotune.settings import TuneSettings
from detectkit.autotune.window_select import regime_advisory
from detectkit.detectors.factory import DetectorFactory

MIN_KEY_HISTORY_DAYS = 14


def _dt(ts64: np.datetime64) -> datetime:
    return datetime(1970, 1, 1) + timedelta(
        milliseconds=int(ts64.astype("datetime64[ms]").astype(np.int64))
    )


def _directional_flags(results: list, direction: str | None) -> tuple[np.ndarray, np.ndarray]:
    """Flags kept by the alerting ``direction`` (up / down / any), and the scored mask."""
    n = len(results)
    flags = np.zeros(n, dtype=bool)
    scored = np.zeros(n, dtype=bool)
    for i, r in enumerate(results):
        if r.confidence_lower is None or r.confidence_upper is None:
            continue
        scored[i] = True
        if not r.is_anomaly:
            continue
        v = r.processed_value if r.processed_value is not None else r.value
        below = v is not None and v < r.confidence_lower
        if direction == "down":
            flags[i] = below
        elif direction == "up":
            flags[i] = not below
        else:
            flags[i] = True
    return flags, scored


class _Log:
    def __init__(self, on_stage: Callable[[str, str], None] | None) -> None:
        self.entries: list[dict[str, Any]] = []
        self._on_stage = on_stage

    def __call__(self, stage: str, message: str, **fields: Any) -> None:
        self.entries.append({"stage": stage, "message": message, "fields": fields})
        if self._on_stage is not None:
            self._on_stage(stage, message)


def _recipe(
    data: dict[str, np.ndarray],
    settings: TuneSettings,
    log: _Log,
    per_day: int,
) -> tuple[str, dict[str, Any], list[list[str]] | None]:
    values = np.asarray(data["value"], dtype=float)
    n = len(values)
    transform = value_transform(values)
    log(
        "profile",
        f"{n:,} points ({n / per_day / 7:.1f} weeks); value type → transform "
        f"{transform or 'none'}",
        transform=transform,
    )

    candidates = [c for c in (data.get("seasonality_columns") or []) if c != "is_holiday"]
    if settings.allowed_seasonality:
        candidates = [c for c in candidates if c in settings.allowed_seasonality]
    comps: list[list[str]] = []
    lookback = 0
    if settings.force_seasonality:
        comps = [[c] if isinstance(c, str) else list(c) for c in settings.force_seasonality]
        lookback = 56 * per_day
        log("keys", f"pinned by force_seasonality: {comps}", components=comps)
    elif not candidates:
        log(
            "keys",
            "no seasonality columns in the loaded data — declare seasonality_columns "
            "(e.g. [hour, day_of_week]) or query seasonality keys to let autotune test them",
        )
    elif n < MIN_KEY_HISTORY_DAYS * per_day:
        log(
            "keys",
            f"only {n / per_day:.1f} days of history; keys need {MIN_KEY_HISTORY_DAYS} — "
            "rerun once more history is loaded",
        )
    else:
        sel = select_keys(data, candidates=candidates, transform=transform, per_day=per_day)
        for key, why in sel.skipped.items():
            log("keys", f"skipped {key}: {why}")
        for line in sel.log:
            log("keys", line)
        comps, lookback = sel.components, sel.lookback
        log(
            "keys",
            "chosen: " + (" + ".join("×".join(c) for c in comps) or "none"),
            components=comps,
            lookback=lookback,
        )

    if comps:
        window = int(min(7 * per_day, max(24, n // 3)))
        params: dict[str, Any] = {
            "window_size": window,
            "min_samples": int(min(window, max(24, window // 7))),
            "min_samples_per_group": MIN_SAMPLES_PER_COMBO,
            "seasonality_components": comps,
            "seasonality_mode": "baseline",
            "seasonality_lookback": int(lookback),
            "stabilization": "clamp",
        }
        if transform:
            params["transform"] = transform
        dtype = "mad"
        why = (
            f"mad, seasonality_mode baseline: level over {window} points, profile over "
            f"{lookback} points ({lookback / per_day:.0f} days), clamp"
        )
    else:
        dtype, params = "autoreg", {}
        why = "autoreg (no seasonal keys): a short-range dynamics model, clamp on"
    params.update(settings.fixed_params)
    log("recipe", why, detector_type=dtype)
    return dtype, params, comps or None


def run_profile_engine(
    *,
    metric_name: str,
    data: dict[str, np.ndarray],
    ground_truth: GroundTruth,
    interval_seconds: int,
    settings: TuneSettings,
    on_stage: Callable[[str, str], None] | None = None,
) -> AutoTuneResult:
    timestamps = data["timestamp"]
    n = int(len(timestamps))
    if n == 0:
        raise AutoTuneError(
            "no datapoints to tune on — run `dtk run --select <metric> --steps load` first"
        )
    per_day = max(1, round(86400 / interval_seconds))
    log = _Log(on_stage)
    gt = ground_truth
    supervised = gt.mode == TuneMode.SUPERVISED
    budget = settings.alert_budget_per_week
    log(
        "labels",
        f"{gt.n_intervals} interval(s) + {gt.n_points} point(s) → {gt.mode.value}; "
        + (
            f"labels pick the threshold within ≤ {budget:g} alerts/week"
            if supervised
            else f"threshold calibrated to ≤ {budget:g} excess alerts/week"
        ),
        mode=gt.mode.value,
    )

    advisory = regime_advisory(data["value"], timestamps)
    if advisory is not None:
        log("regime", advisory[0], **advisory[1])

    dtype, params, comps = _recipe(data, settings, log, per_day)
    window_points = max(4, round(4 * 3600 / interval_seconds))
    rule = AlertRule(consecutive=3, window=window_points, share=0.5)

    rows: list[dict[str, Any]] = []
    for threshold in settings.profile_threshold_grid:
        trial = {**params, "threshold": threshold}
        detector = DetectorFactory.create(dtype, trial)
        flags, scored = _directional_flags(detector.detect(data), settings.alert_direction)
        if not scored.any():
            raise AutoTuneError(f"{dtype} scored no point on {n} datapoints — load more history")
        first = int(np.argmax(scored))
        weeks = max((n - first) / (7 * per_day), 1e-9)
        alerts = [a for a in simulate_alerts(flags, rule) if a.fire >= first]
        rows.append(
            {
                "threshold": threshold,
                "params": trial,
                "detector_id": detector.get_detector_id(),
                "alerts": alerts,
                "per_week": len(alerts) / weeks,
                "first": first,
                "f1": alert_event_f1(alerts, gt.y_true) if supervised else None,
            }
        )
    robust = rows[-1]["per_week"]  # what even the highest threshold still raises
    for r in rows:
        r["excess"] = max(0.0, r["per_week"] - robust)
        log(
            "calibrate",
            f"threshold {r['threshold']:g}: {r['per_week']:.2f} alerts/week "
            f"({r['excess']:.2f} beyond the {robust:.2f} the highest threshold keeps)"
            + (f", event F1 {r['f1']:.2f}" if supervised else ""),
        )

    within = [r for r in rows if r["excess"] <= budget]
    if supervised and within:
        chosen = max(within, key=lambda r: (r["f1"], -r["threshold"]))
        how = f"best event F1 within the budget ({chosen['f1']:.2f})"
    elif within:
        chosen = within[0]
        how = "the lowest threshold within the budget"
    else:
        chosen = rows[-1]
        how = (
            f"no threshold meets ≤ {budget:g} alerts/week — kept the highest; the metric may "
            "need a coarser interval, a wider alert window, or review"
        )
    log("calibrate", f"chosen threshold {chosen['threshold']:g}: {how}")

    first = chosen["first"]
    span = n - first
    in_alert = sum(min(a.end, n) - max(a.onset, first) for a in chosen["alerts"])
    edges = [first] + [a.fire for a in chosen["alerts"]] + [n]
    quiet_days = max(b - a for a, b in zip(edges, edges[1:], strict=False)) / per_day
    log(
        "backtest",
        f"{chosen['per_week']:.2f} alerts/week over {span / per_day:.0f} days, "
        f"{in_alert / max(span, 1):.1%} of the time in alert, longest quiet "
        f"{quiet_days:.1f} days",
        alerts_per_week=round(chosen["per_week"], 3),
        time_in_alert=round(in_alert / max(span, 1), 4),
        longest_quiet_days=round(quiet_days, 2),
    )

    return AutoTuneResult(
        metric_name=metric_name,
        mode=gt.mode.value,
        scoring_metric="event_f1_within_budget" if supervised else "alert_budget",
        training_start=_dt(timestamps[0]),
        training_end=_dt(timestamps[-1]),
        interval_seconds=interval_seconds,
        n_points=n,
        labels_summary={
            "intervals": gt.n_intervals,
            "points": gt.n_points,
            "positive_grid_points": gt.n_positive,
        },
        chosen_seasonality=comps,
        chosen_detector_type=dtype,
        chosen_detector_params=dict(chosen["params"]),
        winning_detector_id=chosen["detector_id"],
        score=float(chosen["f1"]) if supervised else float(chosen["per_week"]),
        cv_per_fold=[],
        cv_stability_penalty=0.0,
        consecutive_anomalies=rule.consecutive,
        candidate_detector_ids=[r["detector_id"] for r in rows],
        anomaly_window=f"{window_points * interval_seconds}s",
        min_anomaly_share=rule.share,
        candidates=[
            {"detector_type": dtype, "params": r["params"], "detector_id": r["detector_id"]}
            for r in rows
        ],
        decision_log=log.entries,
        engine="profile",
    )

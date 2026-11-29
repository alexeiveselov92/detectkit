"""Tests for the label-free ``profile`` autotune engine (RFC 0003 phase 2)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from detectkit.autotune._types import TuneMode
from detectkit.autotune.alert_sim import AlertRule, alert_event_f1, simulate_alerts
from detectkit.autotune.autotuner import run_autotune_engine
from detectkit.autotune.config_emitter import emit_tuned_config
from detectkit.autotune.labels import GroundTruth
from detectkit.autotune.runner import build_settings
from detectkit.autotune.settings import TuneSettings
from detectkit.config.metric_config import AutoTuneConfig, MetricConfig

HOUR_MS = 3_600_000


def _series(days: int = 56, *, seed: int = 5, decoy: bool = True, hour_local: bool = False):
    """Case C-002's shape: hour × a 3-valued cycle key (random restarts) + a decoy key."""
    rng = np.random.default_rng(seed)
    n = days * 24
    hour = np.arange(n) % 24
    cyc, cur = [], 0
    for _ in range(days):
        cur = 1 if (cur in (0, 3) or rng.random() < 0.15) else cur + 1
        cyc.append(cur)
    cycle = np.asarray(cyc)[np.arange(n) // 24]
    curve = np.clip(0.55 - 0.45 * np.cos(2 * np.pi * (hour / 24 - 0.08)), 0.08, None)
    values = 1500 * curve * np.array([0, 1.0, 1.45, 0.65])[cycle] * np.exp(rng.normal(0, 0.06, n))
    keys = {"hour": hour, "cycle_day": cycle}
    if decoy:
        keys["decoy"] = rng.integers(0, 4, size=days)[np.arange(n) // 24]
    if hour_local:
        keys["hour_local"] = (hour + 3) % 24
    sdata = np.array(
        [json.dumps({k: int(v[i]) for k, v in keys.items()}) for i in range(n)], dtype=object
    )
    return {
        "timestamp": (np.datetime64("2026-03-02T00:00:00", "ms") + np.arange(n) * HOUR_MS),
        "value": values,
        "seasonality_data": sdata,
        "seasonality_columns": list(keys),
    }


def _unsup(n: int) -> GroundTruth:
    return GroundTruth(np.zeros(n, dtype=bool), TuneMode.UNSUPERVISED, 0, 0, 0)


def _run(data, gt=None, **settings):
    n = len(data["value"])
    return run_autotune_engine(
        metric_name="orders",
        data=data,
        ground_truth=gt or _unsup(n),
        interval_seconds=3600,
        settings=TuneSettings(engine="profile", **settings),
    )


def test_picks_the_keys_that_matter_and_a_baseline_recipe() -> None:
    result = _run(_series())
    assert result.engine == "profile"
    assert result.chosen_detector_type == "mad"
    keys = {k for comp in result.chosen_seasonality for k in comp}
    assert keys == {"hour", "cycle_day"}  # the decoy is rejected
    params = result.chosen_detector_params
    assert params["seasonality_mode"] == "baseline" and params["transform"] == "log"
    assert params["window_size"] == 168 and 14 * 24 <= params["seasonality_lookback"] <= 56 * 24
    assert result.consecutive_anomalies == 3 and result.min_anomaly_share == 0.5
    assert result.anomaly_window == f"{4 * 3600}s"
    assert result.score <= 1.0  # alerts/week within the default budget
    stages = {e["stage"] for e in result.decision_log}
    assert {"labels", "profile", "keys", "recipe", "calibrate", "backtest"} <= stages


def test_no_rhythm_falls_back_to_autoreg() -> None:
    rng = np.random.default_rng(2)
    data = _series()
    x = np.zeros(len(data["value"]))
    for i in range(1, len(x)):
        x[i] = 0.7 * x[i - 1] + rng.normal()
    data["value"] = 1000 + 30 * x
    result = _run(data)
    assert result.chosen_detector_type == "autoreg" and result.chosen_seasonality is None


def test_short_history_and_missing_keys_are_explained() -> None:
    short = _run(_series(days=10))
    assert short.chosen_detector_type == "autoreg"
    assert any("days of history" in e["message"] for e in short.decision_log)
    data = _series()
    data["seasonality_columns"] = []
    none = _run(data)
    assert any("declare seasonality_columns" in e["message"] for e in none.decision_log)


def test_a_key_that_splits_like_another_is_skipped() -> None:
    result = _run(_series(hour_local=True))
    assert any("splits the series exactly like hour" in e["message"] for e in result.decision_log)
    assert all("hour_local" not in comp for comp in result.chosen_seasonality)


def test_labels_choose_the_threshold_within_the_budget() -> None:
    data = _series()
    n = len(data["value"])
    y = np.zeros(n, dtype=bool)
    for start in (30 * 24 + 9, 44 * 24 + 15, 50 * 24 + 11):
        data["value"][start : start + 5] *= 0.5
        y[start : start + 5] = True
    gt = GroundTruth(y, TuneMode.SUPERVISED, int(y.sum()), 3, 0)
    result = _run(data, gt)
    assert result.mode == "supervised" and result.scoring_metric == "event_f1_within_budget"
    assert result.score > 0.5  # event F1 of the chosen threshold
    calib = [e["message"] for e in result.decision_log if e["stage"] == "calibrate"]
    assert any("best event F1 within the budget" in m for m in calib)


def test_the_budget_moves_the_threshold() -> None:
    data = _series()
    tight = _run(data, alert_budget_per_week=0.01)
    loose = _run(data, alert_budget_per_week=50)
    assert tight.chosen_detector_params["threshold"] >= loose.chosen_detector_params["threshold"]
    assert loose.chosen_detector_params["threshold"] == 3.0


def test_emitted_config_validates(tmp_path: Path) -> None:
    result = _run(_series())
    original = MetricConfig.model_validate(
        {
            "name": "orders",
            "interval": "1h",
            "query": "SELECT 1",
            "query_columns": {
                "timestamp": "timestamp",
                "value": "value",
                "seasonality": ["hour", "cycle_day", "decoy"],
            },
            "detectors": [{"type": "mad"}],
            "alerting": [{"channels": ["slack"], "direction": "down"}],
        }
    )
    (tmp_path / "metrics").mkdir()
    path = tmp_path / "metrics" / "orders.yml"
    out, text, _run_id = emit_tuned_config(
        original_config=original, original_path=path, result=result, project_root=tmp_path
    )
    assert "Engine          : profile" in text and "seasonality_mode: baseline" in text
    assert "--engine profile" in text
    assert out.name.startswith("orders__tuned_")


def test_config_engine_and_budget_validation() -> None:
    cfg = AutoTuneConfig(engine="profile", alert_budget_per_week=2)
    from detectkit.autotune._types import ScoringMetric

    s = build_settings(scoring=ScoringMetric.MCC, autotune_cfg=cfg, direction="down")
    assert s.engine == "profile" and s.alert_budget_per_week == 2 and s.alert_direction == "down"
    assert (
        build_settings(scoring=ScoringMetric.MCC, autotune_cfg=cfg, engine="search").engine
        == "search"
    )
    with pytest.raises(ValueError, match="Invalid autotune engine"):
        AutoTuneConfig(engine="magic")
    with pytest.raises(ValueError, match="positive"):
        AutoTuneConfig(alert_budget_per_week=0)


def test_alert_simulation() -> None:
    flags = np.zeros(40, dtype=bool)
    flags[5:9] = True  # a streak of 4
    flags[[20, 22]] = True  # intermittent: only the fraction rule fires
    assert [a.fire for a in simulate_alerts(flags, AlertRule(3))] == [7]
    both = simulate_alerts(flags, AlertRule(3, window=4, share=0.5))
    assert [a.fire for a in both] == [6, 22]
    y = np.zeros(40, dtype=bool)
    y[5:9] = True
    assert alert_event_f1(simulate_alerts(flags, AlertRule(3)), y) == 1.0


def test_cli_profile_engine_dry_run(tmp_path: Path, monkeypatch) -> None:
    pytest.importorskip("duckdb")
    from click.testing import CliRunner

    from detectkit.cli.main import cli

    (tmp_path / "metrics").mkdir()
    (tmp_path / "detectkit_project.yml").write_text("name: proj\ndefault_profile: p\n")
    (tmp_path / "profiles.yml").write_text(
        "default_profile: p\nprofiles:\n  p:\n    type: duckdb\n    path: ./state.duckdb\n"
        "    internal_schema: detectkit\n    data_schema: main\n"
    )
    (tmp_path / "metrics" / "orders.yml").write_text("""name: orders
interval: 1h
seasonality_columns: [hour, day_of_week]
query: |
  SELECT ts AS timestamp,
         100 * (1.2 + sin(2 * pi() * (hour(ts) - 6) / 24)) * (CASE WHEN dayofweek(ts) IN (0, 6) THEN 0.7 ELSE 1 END)
         * (1 + 0.05 * (random() - 0.5)) AS value
  FROM generate_series(TIMESTAMP '{{ dtk_start_time }}', TIMESTAMP '{{ dtk_end_time }}',
                       INTERVAL '{{ interval_seconds }} seconds') AS t(ts)
  WHERE ts < TIMESTAMP '{{ dtk_end_time }}'
loading_start_time: "2026-01-01 00:00:00"
loading_batch_size: 10000
detectors:
  - type: mad
alerting:
  - channels: [slack]
    direction: down
""")
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    loaded = runner.invoke(
        cli, ["run", "--select", "orders", "--steps", "load", "--to", "2026-02-26"]
    )
    assert loaded.exit_code == 0, loaded.output
    res = runner.invoke(cli, ["autotune", "--select", "orders", "--engine", "profile", "--dry-run"])
    assert res.exit_code == 0, res.output
    assert "Engine: profile" in res.output and "SEASONAL KEYS" in res.output
    assert "chosen: hour" in res.output

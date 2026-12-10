"""An alerting block's ``detectors:`` scope (issue #160).

Detectors are metric-level, and every block used to form its quorum over all of
them, so "the band pages the team, the floor pages on-call" could not be said. A
block may now name the detectors that feed its quorum. These tests pin the config
rules, the id contract (unset = unchanged), and that the live decision, the
recovery check and the pure replay all judge only the scoped detections.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import numpy as np
import pytest
import yaml

from detectkit.alerting.orchestrator import AlertConditions, AlertOrchestrator, DetectionRecord
from detectkit.config.metric_config import AlertConfig, MetricConfig
from detectkit.core.interval import Interval
from detectkit.orchestration.task_manager import make_alert_config_id
from detectkit.utils.datetime_utils import now_utc_naive

BASE: dict[str, Any] = {
    "name": "m",
    "interval": "1h",
    "query": "SELECT 1",
    "detectors": [
        {"type": "mad"},
        {"type": "manual_bounds", "params": {"lower_bound": 30}},
        {"type": "manual_bounds", "params": {"upper_bound": 900}},
    ],
}


def _cfg(*blocks: dict[str, Any]) -> MetricConfig:
    return MetricConfig.model_validate({**BASE, "alerting": list(blocks)})


# ── config ───────────────────────────────────────────────────────────────────


def test_types_and_positions_resolve() -> None:
    cfg = _cfg({"channels": ["a"], "detectors": ["mad"]}, {"channels": ["b"], "detectors": [2, 1]})
    assert cfg.alerting is not None
    assert cfg.alert_detector_indexes(cfg.alerting[0]) == [0]
    assert cfg.alert_detector_indexes(cfg.alerting[1]) == [2, 1]
    assert _cfg({"channels": ["a"]}).alert_detector_indexes(AlertConfig(channels=["a"])) is None


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ({"detectors": ["zscore"]}, "no detector of type 'zscore'"),
        ({"detectors": ["manual_bounds"]}, "name them by position"),
        ({"detectors": [3]}, "out of range"),
        ({"detectors": []}, "the list is empty"),
        ({"detectors": ["mad"], "min_detectors": 2}, "could never fire"),
    ],
)
def test_a_bad_scope_is_refused_at_load(block: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _cfg({"channels": ["a"], **block})


def test_the_alert_config_id_changes_only_when_a_scope_is_set() -> None:
    plain = AlertConfig(channels=["a"])
    # The id an unscoped block had before the field existed (no "detectors" key).
    assert make_alert_config_id(plain) == make_alert_config_id(AlertConfig(channels=["a"]))
    assert make_alert_config_id(AlertConfig(channels=["a"], detectors=["mad"])) != (
        make_alert_config_id(plain)
    )


# ── the orchestrator ────────────────────────────────────────────────────────

T0 = datetime(2026, 12, 1, 0, 0, 0)


def _rec(i: int, detector_id: str, anomalous: bool) -> DetectionRecord:
    return DetectionRecord(
        timestamp=np.datetime64(T0 + timedelta(hours=i), "ms"),
        detector_name=detector_id,
        detector_id=detector_id,
        detector_params="{}",
        value=10.0 if anomalous else 100.0,
        is_anomaly=anomalous,
        confidence_lower=30.0,
        confidence_upper=None,
        direction="down" if anomalous else "none",
        severity=1.0 if anomalous else 0.0,
        detection_metadata={},
    )


def _series(n: int, floor_breaks: set[int]) -> list[DetectionRecord]:
    """A band detector that never fires and a floor that fires at *floor_breaks*."""
    out: list[DetectionRecord] = []
    for i in range(n):
        out.append(_rec(i, "band", False))
        out.append(_rec(i, "floor", i in floor_breaks))
    return out


def _orch(scope: frozenset[str] | None, internal: Any = None) -> AlertOrchestrator:
    return AlertOrchestrator(
        metric_name="m",
        alert_config_id="cfg",
        interval=Interval("1h"),
        internal=internal,
        conditions=AlertConditions(min_detectors=1, direction="any", consecutive_anomalies=2),
        alert_config=SimpleNamespace(
            alert_cooldown=None,
            cooldown_reset_on_recovery=True,
            notify_on_recovery=True,
            no_data_alert=False,
        ),
        detector_ids=scope,
    )


def test_the_live_decision_counts_only_the_scoped_detectors() -> None:
    internal = mock.Mock()
    internal.get_last_alert_timestamp.return_value = None
    internal.get_recent_detections.return_value = []
    recent = _series(6, {4, 5})
    assert _orch(None, internal).should_alert(recent)[0] is True
    assert _orch(frozenset({"floor"}), internal).should_alert(recent)[0] is True
    assert _orch(frozenset({"band"}), internal).should_alert(recent)[0] is False


def test_the_replay_agrees_with_the_live_decision() -> None:
    records = _series(12, {4, 5, 6})
    start, end = T0, T0 + timedelta(hours=11)

    def kinds(scope: frozenset[str] | None) -> list[str]:
        return [e.kind for e in _orch(scope).replay(records, {}, start, end)]

    assert "anomaly" in kinds(None)
    assert "anomaly" in kinds(frozenset({"floor"}))
    assert "anomaly" not in kinds(frozenset({"band"}))


def test_recovery_ignores_an_out_of_scope_detector_still_breaching() -> None:
    """The band block alerted; now only the floor breaches. The band block has recovered."""
    internal = mock.Mock()
    last_alert = now_utc_naive() - timedelta(hours=2)
    internal.get_last_alert_timestamp.return_value = last_alert
    internal.get_last_recovery_timestamp.return_value = None
    latest = datetime(2026, 12, 1, 10, 0, 0)
    internal.get_recent_detections.return_value = [
        {
            "timestamp": latest,
            "detector_ids": ["band", "floor"],
            "detector_names": ["mad", "manual_bounds"],
            "detector_params_list": ["{}", "{}"],
            "detection_metadata_list": [None, None],
            "is_anomaly_flags": [False, True],
            "confidence_lowers": [30.0, 30.0],
            "confidence_uppers": [200.0, None],
            "value": 10.0,
        }
    ]
    assert _orch(frozenset({"band"}), internal)._check_recovery_since_last_alert(last_alert)
    assert not _orch(None, internal)._check_recovery_since_last_alert(last_alert)


# ── `dtk run` end to end: two blocks, two channels, two detectors ────────────

duckdb = pytest.importorskip("duckdb")

SQL = (
    "SELECT ts AS timestamp, 1000 AS value FROM generate_series("
    "TIMESTAMP '{{ dtk_start_time }}', TIMESTAMP '{{ dtk_end_time }}', "
    "INTERVAL '{{ interval_seconds }} seconds') t(ts) "
    "WHERE ts < TIMESTAMP '{{ dtk_end_time }}'"
)


def test_dtk_run_routes_each_detector_to_its_own_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from click.testing import CliRunner

    from detectkit.cli.main import cli

    (tmp_path / "metrics").mkdir()
    (tmp_path / "detectkit_project.yml").write_text(
        yaml.safe_dump({"name": "p", "default_profile": "local"})
    )
    (tmp_path / "profiles.yml").write_text(
        yaml.safe_dump(
            {
                "default_profile": "local",
                "profiles": {"local": {"type": "duckdb", "path": str(tmp_path / "s.duckdb")}},
                "alert_channels": {
                    "team": {"type": "mattermost", "webhook_url": "http://team.invalid/x"},
                    "oncall": {"type": "mattermost", "webhook_url": "http://oncall.invalid/x"},
                },
            }
        )
    )
    body = {
        "name": "m",
        "interval": "1h",
        "loading_start_time": (now_utc_naive() - timedelta(days=2)).strftime("%Y-%m-%d 00:00:00"),
        "query": SQL,
        "detectors": [
            {"type": "manual_bounds", "params": {"upper_bound": 5000}},  # never breached
            {"type": "manual_bounds", "params": {"upper_bound": 500}},  # always breached
        ],
        "alerting": [
            {"channels": ["team"], "detectors": [0], "consecutive_anomalies": 1},
            {"channels": ["oncall"], "detectors": [1], "consecutive_anomalies": 1},
        ],
    }
    (tmp_path / "metrics" / "m.yml").write_text(yaml.safe_dump(body))
    monkeypatch.chdir(tmp_path)
    urls: list[str] = []

    def fake_post(url: str, data: Any = None, **_: Any) -> Any:
        urls.append(url)
        json.loads(data)
        return mock.Mock(raise_for_status=lambda: None)

    with mock.patch("detectkit.alerting.channels.webhook.requests.post", fake_post):
        run = CliRunner().invoke(cli, ["run", "--select", "*"])
    assert run.exit_code == 0, run.output
    assert urls == ["http://oncall.invalid/x"]  # unscoped, both channels would fire

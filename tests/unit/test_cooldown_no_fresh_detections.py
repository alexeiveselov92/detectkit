"""No fresh detections since the last alert is not a recovery (issue #200).

A run that sees no detection written after the last alert (the scheduler runs more
often than the metric's interval, or the source hasn't produced the next point yet)
used to count as "recovered". That reset the cooldown, so a still-anomalous metric
re-alerted on every such run; with ``cooldown_reset_on_recovery: false`` and
``notify_on_recovery`` the same check sent a false all-clear instead. These tests pin
that the live check, the cooldown, the recovery path and the pure replay all treat
"nothing new" as "not recovered", while a fresh clean point still recovers.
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
from detectkit.core.interval import Interval
from detectkit.utils.datetime_utils import now_utc_naive

# ── the live check (mocked state) ────────────────────────────────────────────


def _row(ts: datetime, *, is_anomaly: bool) -> dict[str, Any]:
    """One ``get_recent_detections`` row (one detector at one timestamp)."""
    return {
        "timestamp": ts,
        "detector_ids": ["id_mb"],
        "detector_names": ["manual_bounds"],
        "detector_params_list": ['{"upper_bound": 500}'],
        "detection_metadata_list": [None],
        "is_anomaly_flags": [is_anomaly],
        "confidence_lowers": [None],
        "confidence_uppers": [500.0],
        "value": 1000.0 if is_anomaly else 100.0,
    }


def _live(
    *,
    fresh: list[dict[str, Any]],
    cooldown: str | None = "1d",
    reset_on_recovery: bool = True,
) -> AlertOrchestrator:
    """An orchestrator whose last alert went out a minute ago.

    ``fresh`` is what ``get_recent_detections`` returns for every fetch: the rows
    written after the alert (the ``created_after`` fetch) and the window fetch alike.
    """
    internal = mock.Mock()
    internal.get_last_alert_timestamp.return_value = now_utc_naive() - timedelta(minutes=1)
    internal.get_last_recovery_timestamp.return_value = None
    internal.get_recent_detections.return_value = fresh
    return AlertOrchestrator(
        metric_name="m",
        alert_config_id="cfg",
        interval=Interval("1h"),
        internal=internal,
        conditions=AlertConditions(min_detectors=1, direction="any", consecutive_anomalies=1),
        alert_config=SimpleNamespace(
            alert_cooldown=cooldown,
            cooldown_reset_on_recovery=reset_on_recovery,
            notify_on_recovery=True,
            no_data_alert=False,
        ),
    )


LATEST = datetime(2026, 12, 1, 10, 0, 0)


def test_no_fresh_detections_is_not_a_recovery() -> None:
    orch = _live(fresh=[])
    assert orch._check_recovery_since_last_alert(now_utc_naive()) is False


def test_a_fresh_clean_point_is_a_recovery() -> None:
    orch = _live(fresh=[_row(LATEST, is_anomaly=False)])
    assert orch._check_recovery_since_last_alert(now_utc_naive()) is True


def test_a_fresh_anomalous_point_is_not_a_recovery() -> None:
    orch = _live(fresh=[_row(LATEST, is_anomaly=True)])
    assert orch._check_recovery_since_last_alert(now_utc_naive()) is False


def test_the_cooldown_holds_when_nothing_new_was_detected() -> None:
    assert _live(fresh=[])._is_in_cooldown() is True


def test_the_cooldown_still_resets_on_a_real_recovery() -> None:
    assert _live(fresh=[_row(LATEST, is_anomaly=False)])._is_in_cooldown() is False


def test_no_recovery_is_sent_when_nothing_new_was_detected() -> None:
    orch = _live(fresh=[], reset_on_recovery=False)
    # The alert step passes the latest stored (still anomalous) point.
    stale = [
        DetectionRecord(
            timestamp=np.datetime64(LATEST, "ms"),
            detector_name="manual_bounds",
            detector_id="id_mb",
            detector_params='{"upper_bound": 500}',
            value=1000.0,
            is_anomaly=True,
            confidence_lower=None,
            confidence_upper=500.0,
            direction="up",
            severity=1.0,
            detection_metadata={},
        )
    ]
    assert orch.should_send_recovery(stale) == (False, None)


# ── the pure replay ──────────────────────────────────────────────────────────

START = datetime(2024, 1, 1, 12, 0, 0)
STEP = np.timedelta64(10, "m")


def _ts(i: int) -> np.datetime64:
    return np.datetime64(START, "ms") + STEP * i


def _record(i: int, *, is_anomaly: bool = True) -> DetectionRecord:
    return DetectionRecord(
        timestamp=_ts(i),
        detector_name="mad",
        detector_id="id_mad",
        detector_params="{}",
        value=100.0,
        is_anomaly=is_anomaly,
        confidence_lower=0.0,
        confidence_upper=50.0,
        direction="up" if is_anomaly else "none",
        severity=1.0 if is_anomaly else 0.0,
        detection_metadata={},
    )


def _replay_orch(**alert_config: Any) -> AlertOrchestrator:
    cfg = {
        "no_data_alert": False,
        "notify_on_recovery": True,
        "alert_cooldown": None,
        "cooldown_reset_on_recovery": True,
    }
    cfg.update(alert_config)
    return AlertOrchestrator(
        metric_name="m",
        alert_config_id="cfg",
        interval=Interval("10min"),
        conditions=AlertConditions(min_detectors=1, direction="up", consecutive_anomalies=1),
        alert_config=SimpleNamespace(**cfg),
    )


def test_replay_does_not_recover_across_a_detection_gap() -> None:
    # Anomalous at 0 (fires), no detections at 1..3, clean at 4.
    detections = [_record(0), _record(4, is_anomaly=False)]
    value_at = {_ts(i): 100.0 for i in range(5)}
    orch = _replay_orch(alert_cooldown="1d")

    events = orch.replay(
        detections, value_at, START, START + timedelta(minutes=40), track_resolution=True
    )

    assert [(e.kind, e.timestamp) for e in events] == [
        ("anomaly", _ts(0)),
        ("resolved", _ts(4)),
        ("recovery", _ts(4)),
    ]


# ── `dtk run` end to end (DuckDB state, webhook posts captured) ──────────────

duckdb = pytest.importorskip("duckdb")

SQL = (
    "SELECT ts AS timestamp, 1000 AS value FROM generate_series("
    "TIMESTAMP '{{ dtk_start_time }}', TIMESTAMP '{{ dtk_end_time }}', "
    "INTERVAL '{{ interval_seconds }} seconds') t(ts) "
    "WHERE ts < TIMESTAMP '{{ dtk_end_time }}'"
)


def _project(root: Path, alerting: dict[str, Any]) -> Path:
    (root / "metrics").mkdir(parents=True)
    (root / "detectkit_project.yml").write_text(
        yaml.safe_dump({"name": "p", "default_profile": "local"})
    )
    (root / "profiles.yml").write_text(
        yaml.safe_dump(
            {
                "default_profile": "local",
                "profiles": {"local": {"type": "duckdb", "path": str(root / "s.duckdb")}},
                "alert_channels": {
                    "hook": {"type": "mattermost", "webhook_url": "http://hook.invalid/x"}
                },
            }
        )
    )
    start = (now_utc_naive() - timedelta(days=2)).strftime("%Y-%m-%d 00:00:00")
    body = {
        "name": "m",
        "interval": "1h",
        "loading_start_time": start,
        "query": SQL,
        # every point breaches, so the metric never recovers
        "detectors": [{"type": "manual_bounds", "params": {"upper_bound": 500}}],
        "alerting": {"channels": ["hook"], "consecutive_anomalies": 1, **alerting},
    }
    (root / "metrics" / "m.yml").write_text(yaml.safe_dump(body))
    return root


def _run_twice(root: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[dict[str, Any]]]:
    """Two back-to-back `dtk run`s: the second sees no new datapoint."""
    from click.testing import CliRunner

    from detectkit.cli.main import cli

    monkeypatch.chdir(root)
    per_run: list[list[dict[str, Any]]] = []
    for _ in range(2):
        posts: list[dict[str, Any]] = []

        def fake_post(url: str, data: Any = None, _posts: list = posts, **_: Any) -> Any:
            _posts.append(json.loads(data))
            return mock.Mock(raise_for_status=lambda: None)

        with mock.patch("detectkit.alerting.channels.webhook.requests.post", fake_post):
            run = CliRunner().invoke(cli, ["run", "--select", "*"])
        assert run.exit_code == 0, run.output
        per_run.append(posts)
    return per_run


def _title(post: dict[str, Any]) -> str:
    return str(post["attachments"][0]["title"])


def test_dtk_run_keeps_the_cooldown_between_data_points(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _run_twice(_project(tmp_path, {"alert_cooldown": "1d"}), monkeypatch)
    assert len(first) == 1
    assert second == []  # used to re-send the alert


def test_dtk_run_sends_no_false_recovery_between_data_points(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alerting = {
        "alert_cooldown": "1d",
        "cooldown_reset_on_recovery": False,
        "notify_on_recovery": True,
    }
    first, second = _run_twice(_project(tmp_path, alerting), monkeypatch)
    assert len(first) == 1
    assert second == []  # used to send an all-clear for a metric still breaching

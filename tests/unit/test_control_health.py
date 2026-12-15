"""Tests for the label-free metric health (control/health.py) and the replay's resolution markers."""

from __future__ import annotations

from detectkit.control.health import alert_activity, metric_health, summarize

DAY = 86_400_000


def test_alert_activity_spans_open_and_quiet() -> None:
    events = [
        ("c1", 2 * DAY, "anomaly"),
        ("c1", 3 * DAY, "resolved"),
        ("c1", 9 * DAY, "anomaly"),  # still open at the end
        ("c1", 9 * DAY + 10, "no_data"),  # ignored
    ]
    out = alert_activity(events, start_ms=0, end_ms=10 * DAY)
    assert out["open"] is True
    assert abs(out["time_in_alert"] - 0.2) < 1e-9  # day 2-3 + day 9-10
    assert abs(out["longest_quiet_days"] - 7.0) < 1e-9  # day 2 → day 9


def test_alert_activity_merges_overlapping_configs_and_repeat_fires() -> None:
    events = [
        ("a", 1 * DAY, "anomaly"),
        ("a", 2 * DAY, "anomaly"),  # a cooldown re-fire inside the same span
        ("a", 4 * DAY, "recovery"),
        ("b", 3 * DAY, "anomaly"),
        ("b", 5 * DAY, "resolved"),
    ]
    out = alert_activity(events, start_ms=0, end_ms=10 * DAY)
    assert out["open"] is False
    assert abs(out["time_in_alert"] - 0.4) < 1e-9  # union of [1,4) and [3,5)
    assert alert_activity([], start_ms=0, end_ms=10 * DAY)["longest_quiet_days"] == 10.0


def _row(**over):
    row = {
        "enabled": True,
        "error": None,
        "last_point": 1,
        "interval_seconds": 3600,
        "lag_seconds": 1800,
        "loading_delay_seconds": 0,
        "alerts": {"anomaly": 2, "per_week": 1.0, "open": False},
        "time_in_alert": 0.01,
    }
    row.update(over)
    return row


def test_metric_health_precedence() -> None:
    assert metric_health(_row(enabled=False))["status"] == "disabled"
    assert metric_health(_row(error="boom"))["status"] == "error"
    assert metric_health(_row(last_point=None))["status"] == "no_data"
    assert metric_health(_row(lag_seconds=4 * 3600))["status"] == "stale"
    # loading_delay is netted out before judging staleness
    assert (
        metric_health(_row(lag_seconds=4 * 3600, loading_delay_seconds=3 * 3600))["status"]
        != "stale"
    )
    assert (
        metric_health(_row(alerts={"anomaly": 1, "per_week": 9, "open": True}))["status"]
        == "alerting"
    )
    noisy = metric_health(_row(alerts={"anomaly": 30, "per_week": 5.0, "open": False}))
    assert noisy["status"] == "noisy" and "alerts a week" in noisy["reason"]
    assert metric_health(_row(time_in_alert=0.4))["status"] == "noisy"
    assert (
        metric_health(_row(alerts={"anomaly": 0, "per_week": 0.0, "open": False}))["status"]
        == "quiet"
    )
    assert metric_health(_row())["status"] == "ok"
    assert summarize([{"health": {"status": "ok"}}, {"health": {"status": "ok"}}, {}]) == {
        "ok": 2,
        "no_data": 1,
    }


def test_a_healthy_cycle_is_not_stale() -> None:
    """The newest point's timestamp is its bucket's start: a 10-minute metric with a
    10-minute maturity delay, run every 10 minutes and taking a few minutes, sits at
    up to ~35 minutes of raw lag before the next point lands — healthy. Netting only
    the delay called it stale for part of every cycle (prod, 2026-12-15)."""
    ten = 600
    healthy = _row(interval_seconds=ten, loading_delay_seconds=ten, lag_seconds=35 * 60)
    assert metric_health(healthy)["status"] != "stale"
    # Two intervals beyond the bucket and the delay is still stale.
    behind = _row(interval_seconds=ten, loading_delay_seconds=ten, lag_seconds=ten + ten + 2 * ten + 60)
    assert metric_health(behind)["status"] == "stale"


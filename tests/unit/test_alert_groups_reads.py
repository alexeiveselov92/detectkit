"""Reads over alert groups (RFC 0002 phase 4c): list/get, the event marker, the doors."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("duckdb")

from tests.unit.test_anomaly_events import _project  # noqa: E402


def _seed(h, *, opened: datetime, closed: datetime | None, status: str) -> str:
    from detectkit.alerting.grouping import IncidentTracker

    h.internal.ensure_incident_table()
    tracker = IncidentTracker(
        h.internal, window_seconds=1800, max_open_seconds=86400, now=lambda: opened
    )
    inc = tracker.open("orders", "hook", "orders", {"orders": True, "orders__eu": True})
    if status != "open":
        inc.update(status=status, closed_at=closed, last_activity_at=closed)
        h.internal.save_incident(inc)
    return str(inc["incident_id"])


def test_without_grouping_there_is_nothing_and_events_are_unchanged(tmp_path: Path) -> None:
    from detectkit.control.queries import list_alert_groups, list_anomaly_events

    h = _project(tmp_path)
    assert list_alert_groups(h, "all")["groups"] == []
    assert all("alert_groups" not in e for e in list_anomaly_events(h, "all")["events"])


def test_list_and_get_alert_groups(tmp_path: Path) -> None:
    from detectkit.control.errors import InvalidRequestError, NotFoundError
    from detectkit.control.queries import get_alert_group, list_alert_groups

    h = _project(tmp_path)
    gid = _seed(
        h,
        opened=datetime(2026, 1, 1, 1, 45),
        closed=datetime(2026, 1, 1, 2, 30),
        status="resolved",
    )
    listing = list_alert_groups(h, "all")
    assert listing["groups_total"] == 1 and listing["open"] == 0
    (g,) = listing["groups"]
    assert g["group_id"] == gid and g["family"] == "orders" and g["channel"] == "hook"
    assert g["status"] == "resolved" and g["duration_seconds"] == 45 * 60
    assert [m["metric"] for m in g["members"]] == ["orders", "orders__eu"]
    assert g["opened_at"] == "2026-01-01T01:45:00Z"
    json.dumps(listing)

    assert list_alert_groups(h, "all", status="open")["groups"] == []
    assert list_alert_groups(h, "all", family="signups")["groups"] == []
    assert list_alert_groups(h, "7d")["groups"] == []  # long ago
    # an explicit range: the group must be active in it, and opened before its end
    assert len(list_alert_groups(h, "2026-01-01..2026-01-02")["groups"]) == 1
    assert list_alert_groups(h, "2026-01-01T00:00..2026-01-01T01:00")["groups"] == []
    assert list_alert_groups(h, "2026-01-01T03:00..2026-01-02")["groups"] == []
    assert get_alert_group(h, gid)["group_id"] == gid
    with pytest.raises(NotFoundError, match="list_alert_groups"):
        get_alert_group(h, "nope")
    with pytest.raises(InvalidRequestError):
        list_alert_groups(h, "1y")
    with pytest.raises(InvalidRequestError):
        list_alert_groups(h, "all", status="closed")


def test_scope_hides_out_of_scope_members_and_groups(tmp_path: Path) -> None:
    from detectkit.control.queries import list_alert_groups

    h = _project(tmp_path)
    _seed(h, opened=datetime(2026, 1, 1, 1, 45), closed=None, status="open")
    h.metrics_by_name = {k: v for k, v in h.metrics_by_name.items() if k == "orders"}
    (g,) = list_alert_groups(h, "all")["groups"]
    assert [m["metric"] for m in g["members"]] == ["orders"]
    assert g["members_out_of_scope"] == 1
    h.metrics_by_name = {k: v for k, v in h.metrics_by_name.items() if k == "signups"}
    assert list_alert_groups(h, "all")["groups"] == []


def test_an_event_delivered_as_a_group_carries_its_id(tmp_path: Path) -> None:
    from detectkit.control.queries import get_anomaly_event, list_anomaly_events

    h = _project(tmp_path)
    gid = _seed(
        h,
        opened=datetime(2026, 1, 1, 1, 45),
        closed=datetime(2026, 1, 1, 2, 30),
        status="resolved",
    )
    by_head = {e["headline"]: e for e in list_anomaly_events(h, "all")["events"]}
    assert by_head["orders"]["alert_groups"] == [gid]
    assert "alert_groups" not in by_head["signups"]
    assert get_anomaly_event(h, by_head["orders"]["id"], "all")["alert_groups"] == [gid]


def test_the_doors_carry_both_tools() -> None:
    from detectkit.mcp import tools
    from detectkit.mcp.descriptions import TOOL_DESCRIPTIONS
    from detectkit.serve import api_v1

    for name in ("list_alert_groups", "get_alert_group"):
        assert callable(getattr(tools, name)) and name in TOOL_DESCRIPTIONS
    routes = api_v1.build_routes(None)
    matched = api_v1._match(routes, ["projects", "p", "alert-groups"])
    assert matched is not None
    one = api_v1._match(routes, ["projects", "p", "alert-groups", "abc"])
    assert one is not None and one[1]["group"] == "abc"


def test_an_open_event_matches_the_group_its_alert_opened_after_its_last_point() -> None:
    # The run that alerts comes after the data: the group opens past the event's last
    # point. While the event is open it lasts until now for the match; once over, not.
    from types import SimpleNamespace

    from detectkit.control.queries import _mark_groups

    group = {
        "incident_id": "g1",
        "members": ["orders"],
        "opened_at": datetime(2026, 1, 1, 2, 30),
        "closed_at": None,
    }

    def event(open_: bool) -> SimpleNamespace:
        return SimpleNamespace(
            members=[{"metric": "orders"}],
            start=datetime(2026, 1, 1, 1, 40),
            end=datetime(2026, 1, 1, 2, 10),
            open=open_,
        )

    out: dict = {}
    _mark_groups(out, event(True), [group])
    assert out["alert_groups"] == ["g1"]
    over: dict = {}
    _mark_groups(over, event(False), [group])
    assert "alert_groups" not in over

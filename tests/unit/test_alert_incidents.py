"""Incident state across runs (RFC 0002 phase 4b): tracker, flush, table, `dtk run`."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import yaml

from detectkit.alerting.channels.base import AlertData
from detectkit.alerting.grouping import (
    AlertGroupBuffer,
    IncidentTracker,
    MemberInfo,
    PendingAlert,
    plan_alert_groups,
)
from detectkit.alerting.grouping.incidents import format_duration, lock_key
from detectkit.config.metric_config import MetricConfig

T0 = datetime(2026, 12, 1, 12, 0, 0)

MEMBERS = {
    "total": MemberInfo("m", "total", (0, 0)),
    "a": MemberInfo("m", "p=a", (1, 1)),
    "b": MemberInfo("m", "p=b", (1, 1)),
}


class _Store:
    """In-memory stand-in for the incident + lock half of InternalTablesManager."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.locks: set[str] = set()
        self.lock_calls = 0
        self.held_elsewhere: set[str] = set()

    def latest_incident(self, family: str, channel: str) -> dict[str, Any] | None:
        found = [r for r in self.rows.values() if r["family"] == family and r["channel"] == channel]
        if not found:
            return None
        return copy.deepcopy(max(found, key=lambda r: r["opened_at"]))

    def save_incident(self, inc: dict[str, Any]) -> int:
        self.rows[inc["incident_id"]] = copy.deepcopy(inc)
        return 1

    def acquire_lock(self, metric_name, detector_id, process_type, timeout_seconds=3600):
        self.lock_calls += 1
        if metric_name in self.held_elsewhere or metric_name in self.locks:
            return False
        self.locks.add(metric_name)
        return True

    def release_lock(self, metric_name, detector_id, process_type, status, **_):
        self.locks.discard(metric_name)


class _Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def _alert(name: str, *, recovery: bool = False, severity: float = 1.0) -> AlertData:
    return AlertData(
        metric_name=name,
        timestamp=T0,
        timezone="UTC",
        value=10.0,
        confidence_lower=90.0,
        confidence_upper=110.0,
        detector_name="MADDetector",
        detector_params="{}",
        direction="none" if recovery else "down",
        severity=0.0 if recovery else severity,
        detection_metadata={},
        is_recovery=recovery,
    )


class _World:
    """One project's state across runs: a store, a clock, every send and stamp."""

    def __init__(self, failing: set[str] = frozenset()) -> None:
        self.store = _Store()
        self.clock = _Clock()
        self.failing = set(failing)
        self.sent: list[tuple[str, AlertData]] = []
        self.stamped: list[tuple[str, str]] = []
        self.result: Any = None

    def run(self, *events: tuple[str, str], notify: bool = True, channels=("hook",)) -> list:
        """One `dtk run`: *events* are (metric, "alert" | "recovery") decisions."""
        tracker = IncidentTracker(
            self.store,
            window_seconds=1800,
            max_open_seconds=86400,
            now=self.clock,
            lock_wait_seconds=0,
            sleep=lambda _: None,
        )

        world = self

        class _Channel:
            def __init__(self, name: str) -> None:
                self.name = name

            def send(self, data: AlertData, template: Any = None) -> bool:
                world.sent.append((self.name, data))
                return self.name not in world.failing

        buffer = AlertGroupBuffer(
            MEMBERS, create_channels=lambda ns: [_Channel(n) for n in ns], tracker=tracker
        )
        for name, kind in events:
            buffer.add(
                PendingAlert(
                    metric_name=name,
                    kind=kind,  # type: ignore[arg-type]
                    alert_data=_alert(name, recovery=kind == "recovery"),
                    template=None,
                    channel_names=list(channels),
                    info=MEMBERS[name],
                    mark_sent=lambda n=name, k=kind: self.stamped.append((n, k)),
                    notify=notify,
                )
            )
        before = len(self.sent)
        self.result = buffer.flush(echo=lambda _: None)
        return self.sent[before:]

    def incident(self) -> dict[str, Any]:
        (inc,) = self.store.rows.values()
        return inc


def test_the_first_grouped_message_opens_an_incident_unchanged() -> None:
    w = _World()
    (msg,) = w.run(("total", "alert"), ("a", "alert"))
    assert msg[1].incident_note is None  # the 4a message, byte for byte
    assert [m.metric_name for m in msg[1].group] == ["a"]
    inc = w.incident()
    assert inc["status"] == "open" and inc["lead_metric"] == "total"
    assert sorted(inc["members"]) == ["a", "total"]
    assert w.result.groups[0]["incident"] == "opened"
    assert [e["event"] for e in w.result.incidents] == ["opened"]


def test_a_later_alert_joins_with_one_follow_up() -> None:
    w = _World()
    w.run(("total", "alert"))
    w.clock.now += timedelta(hours=1)
    (msg,) = w.run(("b", "alert"))
    data = msg[1]
    assert data.metric_name == "b"
    assert data.incident_note == (
        "Joins the open m incident led by total (since 2026-12-01 12:00 UTC)"
    )
    assert data.has_group_section and data.group == []
    inc = w.incident()
    assert sorted(inc["members"]) == ["b", "total"] and inc["lead_metric"] == "total"
    assert w.result.groups[0]["incident"] == "follow_up"


def test_member_recoveries_are_silent_until_the_last_one() -> None:
    w = _World()
    w.run(("total", "alert"), ("a", "alert"))
    w.clock.now += timedelta(minutes=30)
    assert w.run(("a", "recovery")) == []  # total still anomalous: silent
    assert ("a", "recovery") in w.stamped
    assert w.incident()["status"] == "open"
    w.clock.now += timedelta(hours=1, minutes=40)
    (msg,) = w.run(("total", "recovery"))
    assert msg[1].is_recovery and msg[1].metric_name == "total"
    assert msg[1].incident_note == "Incident resolved · lasted 2h 10m · 2 metrics: a, total"
    assert w.incident()["status"] == "resolved"
    assert w.result.groups[0]["incident"] == "resolved"


def test_without_notify_on_the_lead_the_incident_resolves_silently() -> None:
    w = _World()
    w.run(("total", "alert"), notify=False)
    w.clock.now += timedelta(minutes=20)
    assert w.run(("total", "recovery"), notify=False) == []
    assert w.incident()["status"] == "resolved"
    assert ("total", "recovery") in w.stamped


def test_a_failed_incident_recovery_writes_nothing_so_the_next_run_retries() -> None:
    w = _World()
    w.run(("total", "alert"))
    w.failing.add("hook")
    w.clock.now += timedelta(minutes=20)
    w.run(("total", "recovery"))
    assert w.incident()["status"] == "open"
    assert ("total", "recovery") not in w.stamped
    w.failing.clear()
    (msg,) = w.run(("total", "recovery"))
    assert msg[1].incident_note and w.incident()["status"] == "resolved"


def test_an_idle_incident_expires_and_the_next_alert_opens_a_new_one() -> None:
    w = _World()
    w.run(("total", "alert"))
    w.clock.now += timedelta(hours=25)
    (msg,) = w.run(("a", "alert"))
    assert msg[1].incident_note is None  # a fresh incident: the plain message
    statuses = sorted(r["status"] for r in w.store.rows.values())
    assert statuses == ["expired", "open"]
    assert [e["event"] for e in w.result.incidents] == ["expired", "opened"]


def test_an_alert_within_window_after_resolution_reopens_it() -> None:
    w = _World()
    w.run(("total", "alert"))
    w.clock.now += timedelta(minutes=10)
    w.run(("total", "recovery"))
    w.clock.now += timedelta(minutes=10)
    (msg,) = w.run(("a", "alert"))
    assert msg[1].incident_note.startswith("Reopens the m incident led by total")
    assert w.incident()["status"] == "open"


def test_an_alert_past_the_window_opens_a_new_incident() -> None:
    w = _World()
    w.run(("total", "alert"))
    w.clock.now += timedelta(minutes=10)
    w.run(("total", "recovery"))
    w.clock.now += timedelta(minutes=45)
    (msg,) = w.run(("a", "alert"))
    assert msg[1].incident_note is None
    assert len(w.store.rows) == 2


def test_a_recovery_with_no_incident_and_no_notify_is_dropped_unstamped() -> None:
    w = _World()
    assert w.run(("a", "recovery"), notify=False) == []
    assert w.stamped == [] and w.store.rows == {}


def test_each_channel_has_its_own_incident() -> None:
    w = _World()
    sent = w.run(("total", "alert"), channels=("hook", "team"))
    assert sorted(ch for ch, _ in sent) == ["hook", "team"]
    assert sorted(r["channel"] for r in w.store.rows.values()) == ["hook", "team"]


def test_a_held_family_lock_is_waited_for_then_skipped() -> None:
    w = _World()
    w.store.held_elsewhere.add(lock_key("m"))
    (msg,) = w.run(("total", "alert"))  # delivery never waits forever on a lock
    assert msg[1].metric_name == "total"
    assert w.store.locks == set()


def test_the_lock_is_taken_and_released_per_family() -> None:
    w = _World()
    w.run(("total", "alert"))
    assert w.store.lock_calls == 1 and w.store.locks == set()


def test_format_duration() -> None:
    assert format_duration(30) == "1m"
    assert format_duration(40 * 60) == "40m"
    assert format_duration(130 * 60) == "2h 10m"
    assert format_duration(3 * 86400 + 4 * 3600 + 59) == "3d 4h"


# ── the plan counts the project ───────────────────────────────────────────────


def _config(name: str, slice_: dict[str, str] | None, **extra: Any) -> MetricConfig:
    body: dict[str, Any] = {
        "name": name,
        "interval": "1h",
        "query": "SELECT 1",
        "detectors": [{"type": "mad"}],
        **extra,
    }
    if slice_ is not None:
        body["lineage"] = {"measure": "m", "slice": slice_}
    return MetricConfig(**body)


def test_with_incident_state_a_lone_slice_in_the_run_is_still_grouped() -> None:
    total, a = _config("total", {}), _config("a", {"p": "a"})
    assert plan_alert_groups([a]) == {}  # phase 4a: the run alone
    assert set(plan_alert_groups([a], [total, a])) == {"a"}
    off = _config("total", {}, enabled=False)
    assert plan_alert_groups([a], [off, a]) == {}  # a disabled sibling doesn't count


# ── rendering a note-only section ─────────────────────────────────────────────


def test_a_note_alone_draws_the_section_on_every_channel() -> None:
    from detectkit.alerting.channels.factory import AlertChannelFactory

    data = _alert("b")
    data.incident_note = "Joins the open m incident led by total (since 2026-12-01 12:00 UTC)"
    plain = _alert("b")
    configs = {
        "mattermost": {"webhook_url": "http://x.invalid/h"},
        "slack": {"webhook_url": "http://x.invalid/h"},
        "discord": {"webhook_url": "http://x.invalid/h"},
        "teams": {"webhook_url": "http://x.invalid/h"},
        "googlechat": {"webhook_url": "http://x.invalid/h"},
        "ntfy": {"topic": "t"},
    }
    for kind, cfg in configs.items():
        posts: list[str] = []

        def fake_post(url: str, *args: Any, _posts: list = posts, **kw: Any) -> Any:
            body = kw.get("json")
            _posts.append(json.dumps(body) if body is not None else str(kw.get("data")))
            return mock.Mock(raise_for_status=lambda: None, status_code=200, ok=True)

        channel = AlertChannelFactory.create(kind, cfg)
        with mock.patch("requests.post", fake_post):
            assert channel.send(data) is True, kind
            assert channel.send(plain) is True, kind
        with_note, without = posts
        assert "Joins the open m incident" in with_note.replace("\\u00b7", "·"), kind
        assert "Joins the open" not in without, kind

    text = AlertChannelFactory.create("mattermost", configs["mattermost"]).format_message(
        data, "{metric_name}"
    )
    assert text == "b\n\n" + data.incident_note  # a custom template gets the note appended


# ── the table on a real engine ───────────────────────────────────────────────

duckdb = pytest.importorskip("duckdb")


def _internal(tmp_path: Path):
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager

    manager = DuckDBDatabaseManager(path=str(tmp_path / "s.duckdb"))
    internal = InternalTablesManager(manager)
    internal.ensure_tables()
    return internal


def test_the_table_round_trips_and_clean_prunes_members(tmp_path: Path) -> None:
    internal = _internal(tmp_path)
    assert internal.incident_table_exists() is False  # never by ensure_tables()
    assert internal.latest_incident("m", "hook") is None
    internal.ensure_incident_table()
    tracker = IncidentTracker(internal, window_seconds=1800, max_open_seconds=86400)
    inc = tracker.open("m", "hook", "total", {"total": True, "a": False})
    tracker.join(inc, {"b": True})

    got = internal.latest_incident("m", "hook")
    assert got is not None and got["incident_id"] == inc["incident_id"]
    assert sorted(got["members"]) == ["a", "b", "total"]
    assert got["members"]["a"]["notify_on_recovery"] is False
    assert len(internal.list_incident_records()) == 1  # one row per incident

    assert internal.count_metric_incidents("a") == 1
    internal.purge_metric("a")
    assert sorted(internal.latest_incident("m", "hook")["members"]) == ["b", "total"]
    internal.purge_metric("b")
    internal.purge_metric("total")
    assert internal.list_incident_records() == []


def test_family_locks_are_not_orphaned_metrics(tmp_path: Path) -> None:
    internal = _internal(tmp_path)
    key = lock_key("m")
    assert internal.acquire_lock(key, key, "alert_grouping", timeout_seconds=300)
    internal.release_lock(key, key, "alert_grouping", "completed")
    assert key not in internal.list_known_metric_names()


# ── `dtk run` across runs (DuckDB state, webhook posts captured) ──────────────

SQL = (
    "SELECT ts AS timestamp, {value} AS value FROM generate_series("
    "TIMESTAMP '{{{{ dtk_start_time }}}}', TIMESTAMP '{{{{ dtk_end_time }}}}', "
    "INTERVAL '{{{{ interval_seconds }}}} seconds') t(ts) "
    "WHERE ts < TIMESTAMP '{{{{ dtk_end_time }}}}'"
)


def _project(root: Path) -> Path:
    from detectkit.utils.datetime_utils import now_utc_naive

    (root / "metrics").mkdir(parents=True)
    (root / "detectkit_project.yml").write_text(
        yaml.safe_dump(
            {"name": "p", "default_profile": "local", "correlation": {"alert_grouping": {}}}
        )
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
    for name, value, slice_ in (("total", 1000, {}), ("a", 880, {"p": "a"})):
        body = {
            "name": name,
            "interval": "1h",
            "loading_start_time": start,
            "query": SQL.format(value=value),
            "detectors": [{"type": "manual_bounds", "params": {"upper_bound": value / 2}}],
            # no cooldown: every run re-decides the alert
            "alerting": {"channels": ["hook"], "consecutive_anomalies": 1},
            "lineage": {"measure": "m", "slice": slice_},
        }
        (root / "metrics" / f"{name}.yml").write_text(yaml.safe_dump(body))
    return root


def _run(root: Path, monkeypatch: pytest.MonkeyPatch, select: str = "*") -> tuple[dict, list]:
    from click.testing import CliRunner

    from detectkit.cli.main import cli

    posts: list[dict[str, Any]] = []

    def fake_post(url: str, data: Any = None, **_: Any) -> Any:
        posts.append(json.loads(data))
        return mock.Mock(raise_for_status=lambda: None)

    monkeypatch.chdir(root)
    try:
        runner = CliRunner(mix_stderr=False)  # click < 8.2 mixes stderr into stdout
    except TypeError:
        runner = CliRunner()
    with mock.patch("detectkit.alerting.channels.webhook.requests.post", fake_post):
        run = runner.invoke(cli, ["run", "--select", select, "--json"])
    assert run.exit_code == 0, run.output
    return json.loads(run.stdout), posts


def test_dtk_run_opens_then_follows_up_across_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    first, posts1 = _run(root, monkeypatch)
    assert len(posts1) == 1
    assert "Joins the open" not in json.dumps(posts1[0])
    assert [e["event"] for e in first["incidents"]] == ["opened"]

    second, posts2 = _run(root, monkeypatch, select="a")  # one slice still joins
    assert len(posts2) == 1
    assert "Joins the open m incident led by total" in json.dumps(posts2[0])
    assert second["alert_groups"][0]["incident"] == "follow_up"
    assert second["alert_groups"][0]["incident_id"] == first["alert_groups"][0]["incident_id"]

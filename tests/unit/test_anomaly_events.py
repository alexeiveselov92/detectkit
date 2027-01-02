"""Anomaly events on read (RFC 0002 phase 2): episodes, structural grouping, the tools."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from detectkit.control.events import Episode, build_events, metric_episodes

T0 = datetime(2026, 1, 1)
STEP = 600


def _ep(
    metric: str, a: int, b: int, *, kind: str = "anomaly", dev: float | None = -0.3, absdev=None
):
    return Episode(
        metric=metric,
        kind=kind,
        start=T0 + timedelta(seconds=a * STEP),
        end=T0 + timedelta(seconds=b * STEP),
        interval_seconds=STEP,
        points=b - a + 1,
        direction="down",
        deviation=dev,
        abs_deviation=absdev,
        alerted=True,
    )


PAIRS = {
    frozenset({"total", "slice_a"}): {"reason": "lineage", "measure": "m"},
    frozenset({"total", "slice_b"}): {"reason": "lineage", "measure": "m"},
    frozenset({"slice_a", "slice_b"}): {"reason": "lineage", "measure": "m"},
    frozenset({"rooms", "rounds"}): {"reason": "same_source", "tables": ["raw.rooms"]},
}
ROLES = {
    "total": {"slice_a": "slice", "slice_b": "slice"},
    "slice_a": {"total": "total", "slice_b": "sibling"},
    "slice_b": {"total": "total", "slice_a": "sibling"},
}
TOTALS = {"total"}


def _build(*eps: Episode):
    return build_events(list(eps), PAIRS, ROLES, TOTALS)


# ── the pure core ───────────────────────────────────────────────────────────


def test_a_total_and_its_slice_are_one_event_headed_by_the_total() -> None:
    events = _build(
        _ep("slice_a", 10, 14, dev=-0.6, absdev=-80.0),
        _ep("total", 11, 14, dev=-0.1, absdev=-100.0),
    )
    assert len(events) == 1
    ev = events[0]
    assert ev.headline == "total"
    roles = {m["metric"]: m["role"] for m in ev.members}
    assert roles == {"total": "headline", "slice_a": "slice"}
    slice_member = next(m for m in ev.members if m["metric"] == "slice_a")
    assert slice_member["share_of_headline_deviation"] == pytest.approx(0.8)
    assert ev.edges == [{"a": "slice_a", "b": "total", "reason": "lineage", "measure": "m"}]
    assert ev.start == T0 + timedelta(seconds=10 * STEP)


def test_siblings_alone_group_and_the_bigger_move_leads() -> None:
    (ev,) = _build(_ep("slice_a", 10, 12, dev=-0.2), _ep("slice_b", 11, 13, dev=-0.7))
    assert ev.headline == "slice_b"
    assert {m["metric"]: m["role"] for m in ev.members}["slice_a"] == "sibling"


def test_overlap_without_structure_never_merges_but_is_listed() -> None:
    events = _build(_ep("total", 10, 14), _ep("rooms", 11, 13))
    assert len(events) == 2
    by_head = {e.headline: e for e in events}
    assert [n["metric"] for n in by_head["total"].also_anomalous] == ["rooms"]
    assert by_head["total"].also_anomalous[0]["event"] == by_head["rooms"].id


def test_related_but_apart_in_time_stays_apart() -> None:
    events = _build(_ep("total", 10, 12), _ep("slice_a", 40, 42))
    assert len(events) == 2 and all(e.also_anomalous == [] for e in events)


def test_overlap_tolerance_is_two_points() -> None:
    assert len(_build(_ep("total", 10, 12), _ep("slice_a", 14, 16))) == 1
    assert len(_build(_ep("total", 10, 12), _ep("slice_a", 15, 16))) == 2


def test_a_source_outage_groups_its_no_data_episodes() -> None:
    (ev,) = _build(
        _ep("rooms", 10, 12, kind="no_data", dev=None),
        _ep("rounds", 10, 12, kind="no_data", dev=None),
    )
    assert {m["metric"] for m in ev.members} == {"rooms", "rounds"}
    assert ev.edges[0]["reason"] == "same_source"


def test_ids_are_stable_and_events_are_newest_first() -> None:
    a = _build(_ep("total", 50, 52), _ep("rooms", 10, 12))
    b = _build(_ep("rooms", 10, 12), _ep("total", 50, 52))
    assert [e.id for e in a] == [e.id for e in b]
    assert [e.headline for e in a] == ["total", "rooms"]


# ── episodes from records ───────────────────────────────────────────────────


@dataclass
class _Rec:
    timestamp: np.datetime64
    is_anomaly: bool
    direction: str
    value: float = 50.0
    confidence_lower: float | None = 90.0
    confidence_upper: float | None = 110.0


def _ts(i: int) -> np.datetime64:
    return np.datetime64(T0 + timedelta(seconds=i * STEP), "ms")


def _episodes(records, *, min_detectors=1, direction="any", alerts=(), values=None, n=30):
    ts = np.array([_ts(i) for i in range(n)])
    vals = np.array(values if values is not None else [100.0] * n, dtype=object)
    return metric_episodes(
        metric="m",
        interval_seconds=STEP,
        records=records,
        timestamps=ts,
        values=vals,
        min_detectors=min_detectors,
        direction=direction,
        alert_times=alerts,
        window_end=T0 + timedelta(seconds=(n - 1) * STEP),
    )


def test_streaks_bridge_one_missing_point_and_carry_the_deviation() -> None:
    recs = [_Rec(_ts(i), True, "down") for i in (5, 6, 8, 9)] + [_Rec(_ts(20), True, "down")]
    eps = _episodes(recs, alerts=[T0 + timedelta(seconds=9 * STEP)])
    assert [(e.points, e.alerted) for e in eps] == [(4, True), (1, False)]
    assert eps[0].start == T0 + timedelta(seconds=5 * STEP)
    assert eps[0].deviation == pytest.approx(-0.5)
    assert eps[0].abs_deviation == pytest.approx(-200.0)
    assert eps[0].direction == "down"


def test_the_quorum_and_direction_of_the_alert_rule_apply() -> None:
    recs = [
        _Rec(_ts(5), True, "up"),
        _Rec(_ts(5), False, "none"),
        _Rec(_ts(6), True, "down"),
        _Rec(_ts(6), True, "down"),
    ]
    assert [e.start for e in _episodes(recs, min_detectors=2)] == [T0 + timedelta(seconds=6 * STEP)]
    assert [e.direction for e in _episodes(recs, direction="up")] == ["up"]


def test_no_data_streaks_and_open_episodes() -> None:
    values = [100.0] * 30
    values[3] = values[4] = None
    values[29] = None
    recs = [_Rec(_ts(28), True, "up", value=150.0)]
    eps = _episodes(recs, values=values)
    kinds = [(e.kind, e.points, e.open) for e in eps]
    assert kinds == [("no_data", 2, False), ("anomaly", 1, True), ("no_data", 1, True)]


# ── end to end through the control layer ────────────────────────────────────

duckdb = pytest.importorskip("duckdb")


def _project(tmp_path: Path):
    from detectkit.cli.commands.run import select_metrics
    from detectkit.config.project_config import ProjectConfig
    from detectkit.control.project import ProjectHandle
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager
    from detectkit.detectors.factory import DetectorFactory

    (tmp_path / "metrics").mkdir()
    (tmp_path / "detectkit_project.yml").write_text("name: p\ndefault_profile: x\n")
    specs: dict[str, dict[str, Any] | None] = {
        "orders": {"measure": "orders"},
        "orders__eu": {"measure": "orders", "slice": {"region": "eu"}},
        "signups": None,
    }
    for name, lineage in specs.items():
        body: dict[str, Any] = {
            "name": name,
            "interval": STEP,
            "query": "SELECT 1",
            "detectors": [{"type": "mad", "params": {"threshold": 3.0}}],
            "alerting": [{"channels": ["c"], "consecutive_anomalies": 2}],
        }
        if lineage:
            body["lineage"] = lineage
        (tmp_path / "metrics" / f"{name}.yml").write_text(yaml.safe_dump(body))
    selected = select_metrics("*", tmp_path)
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    n = 24
    ts = np.array([_ts(i) for i in range(n)]).astype("datetime64[ms]")
    for _path, config in selected:
        values = np.full(n, 100.0)
        flags = np.zeros(n, dtype=bool)
        broken = range(10, 14) if config.name != "signups" else range(11, 13)
        for i in broken:
            values[i] = 40.0
            flags[i] = True
        internal.save_datapoints(
            config.name,
            {
                "timestamp": ts,
                "value": values,
                "seasonality_data": np.array(["{}"] * n, dtype=object),
            },
            STEP,
            [],
        )
        meta = np.array(
            [json.dumps({"direction": "below", "severity": 5.0}) if f else "{}" for f in flags],
            dtype=object,
        )
        internal.save_detections(
            config.name,
            DetectorFactory.detector_id_for_config(config.detectors[0]),
            "MADDetector",
            {
                "timestamp": ts,
                "is_anomaly": flags,
                "confidence_lower": np.full(n, 90.0),
                "confidence_upper": np.full(n, 110.0),
                "value": values,
                "processed_value": values,
                "detection_metadata": meta,
            },
            "{}",
        )
    return ProjectHandle(
        project_root=tmp_path,
        project_config=ProjectConfig(name="p", default_profile="x"),
        profiles_config=None,
        internal=internal,
        profile_name=None,
        selector="*",
        metrics_by_name={c.name: (p, c) for p, c in selected},
        tables_ready=True,
    )


def test_list_and_get_anomaly_events(tmp_path: Path) -> None:
    from detectkit.control.errors import NotFoundError
    from detectkit.control.queries import get_anomaly_event, list_anomaly_events

    h = _project(tmp_path)
    listing = list_anomaly_events(h, "all")
    assert listing["metrics_scanned"] == 3 and listing["events_total"] == 2
    by_head = {e["headline"]: e for e in listing["events"]}
    family = by_head["orders"]
    assert family["metric_count"] == 2 and family["alerted"] is True
    assert {m["metric"]: m["role"] for m in family["members"]} == {
        "orders": "headline",
        "orders__eu": "slice",
    }
    assert family["also_anomalous"] == ["signups"]
    # the list carries each member's move, so a page can show it without the detail
    eu = next(m for m in family["members"] if m["metric"] == "orders__eu")
    assert eu["deviation"] == pytest.approx(-0.6) and eu["direction"] == "down"
    assert list_anomaly_events(h, "all", multi_metric=True)["events_total"] == 1
    assert list_anomaly_events(h, "all", include_unalerted=True)["events_total"] == 2
    assert listing["unalerted_hidden"] == 0
    assert list_anomaly_events(h, "all", include_unalerted=True)["unalerted_hidden"] == 0

    full = get_anomaly_event(h, family["id"], "all")
    assert full["start"] == "2026-01-01T01:40:00Z" and full["end"] == "2026-01-01T02:10:00Z"
    slice_member = next(m for m in full["members"] if m["metric"] == "orders__eu")
    assert slice_member["deviation"] == pytest.approx(-0.6)
    assert slice_member["share_of_headline_deviation"] == pytest.approx(1.0)
    assert full["edges"][0]["reason"] == "lineage"
    assert full["also_anomalous"][0]["event"] == by_head["signups"]["id"]
    json.dumps(full)  # JSON-safe
    with pytest.raises(NotFoundError, match="list_anomaly_events"):
        get_anomaly_event(h, "nope", "all")


def test_scopes_limit_the_also_anomalous_neighbours() -> None:
    scopes = {"total": "a", "slice_a": "a", "rooms": "b", "rounds": "b"}
    eps = [_ep("total", 10, 13), _ep("slice_a", 10, 13), _ep("rooms", 11, 12)]
    one_scope = build_events(list(eps), PAIRS, ROLES, TOTALS)
    split = build_events(list(eps), PAIRS, ROLES, TOTALS, lambda a, b: scopes[a] == scopes[b])
    head = next(e for e in one_scope if e.headline == "total")
    assert [n["metric"] for n in head.also_anomalous] == ["rooms"]
    head = next(e for e in split if e.headline == "total")
    assert head.also_anomalous == []
    assert [m["metric"] for m in head.members] == ["total", "slice_a"]  # lineage still joins


def test_report_events_line(tmp_path: Path) -> None:
    from detectkit.control.queries import metric_report_events, metric_report_html
    from detectkit.reporting import build_report_payload

    h = _project(tmp_path)
    lines = metric_report_events(h, "orders__eu", "all")
    assert len(lines) == 1
    line = lines[0]
    assert line["headline"] == "orders" and line["role"] == "slice"
    assert line["with"] == [{"metric": "orders", "role": "headline", "alerted": True}]
    assert line["also_anomalous"] == ["signups"]
    assert line["share_of_headline_deviation"] == pytest.approx(1.0)
    assert isinstance(line["start"], int) and line["end"] - line["start"] == 3 * STEP * 1000
    json.dumps(lines)

    # a metric alone in its event still shows when something else broke with it
    alone = metric_report_events(h, "signups", "all")
    assert alone[0]["with"] == [] and alone[0]["also_anomalous"] == ["orders", "orders__eu"]

    html = metric_report_html(h, "orders", "all")
    assert line["id"] in html and '"events"' in html

    # `dtk run --report` builds the payload without a project: no events key
    payload = build_report_payload(
        metric_config=h.metrics_by_name["orders"][1], internal=h.internal
    )
    assert "events" not in payload


def test_report_has_no_events_when_nothing_broke_together(tmp_path: Path) -> None:
    from detectkit.control.queries import metric_report_events

    h = _project(tmp_path)
    h.replace_metrics([h.metrics_by_name["orders"]])
    assert metric_report_events(h, "orders", "all") == []


def test_a_looser_block_holds_where_the_first_does_not() -> None:
    recs = [_Rec(_ts(5), True, "down"), _Rec(_ts(6), True, "down")]
    alert = [T0 + timedelta(seconds=6 * STEP)]
    assert _episodes(recs, min_detectors=2, alerts=alert) == []
    eps = metric_episodes(
        metric="m",
        interval_seconds=STEP,
        records=recs,
        timestamps=np.array([_ts(i) for i in range(30)]),
        values=np.array([100.0] * 30, dtype=object),
        alert_times=alert,
        window_end=T0 + timedelta(seconds=29 * STEP),
        quorums=[(None, 2, "down"), (None, 1, "down")],
    )
    assert [(e.points, e.alerted, e.direction) for e in eps] == [(2, True, "down")]


def test_each_block_counts_only_its_detector_scope() -> None:
    @dataclass
    class _Scoped(_Rec):
        detector_id: str = "a"

    recs = [_Scoped(_ts(5), True, "up", detector_id="b")]
    common = {
        "metric": "m",
        "interval_seconds": STEP,
        "records": recs,
        "timestamps": np.array([_ts(i) for i in range(30)]),
        "values": np.array([100.0] * 30, dtype=object),
        "alert_times": [],
        "window_end": T0 + timedelta(seconds=29 * STEP),
    }
    assert metric_episodes(**common, quorums=[(frozenset({"a"}), 1, "any")]) == []
    assert len(metric_episodes(**common, quorums=[(frozenset({"a", "b"}), 1, "any")])) == 1


def test_events_see_an_alert_from_the_second_block(tmp_path: Path) -> None:
    """A metric whose second alerting block (one detector) fired while the first
    (two detectors) did not: the alerted episode is listed, as the overview counts it."""
    from detectkit.cli.commands.run import select_metrics
    from detectkit.config.project_config import ProjectConfig
    from detectkit.control.project import ProjectHandle
    from detectkit.control.queries import list_anomaly_events
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager
    from detectkit.detectors.factory import DetectorFactory

    (tmp_path / "metrics").mkdir()
    (tmp_path / "detectkit_project.yml").write_text("name: p\ndefault_profile: x\n")
    body = {
        "name": "rooms",
        "interval": STEP,
        "query": "SELECT 1",
        "detectors": [
            {"type": "mad", "params": {"threshold": 3.0}},
            {"type": "mad", "params": {"threshold": 5.0}},
        ],
        "alerting": [
            {"channels": ["c"], "min_detectors": 2, "consecutive_anomalies": 2},
            {"channels": ["c"], "min_detectors": 1, "consecutive_anomalies": 2},
        ],
    }
    (tmp_path / "metrics" / "rooms.yml").write_text(yaml.safe_dump(body))
    selected = select_metrics("*", tmp_path)
    config = selected[0][1]
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    n = 24
    ts = np.array([_ts(i) for i in range(n)]).astype("datetime64[ms]")
    values = np.full(n, 100.0)
    values[10:13] = 40.0
    internal.save_datapoints(
        "rooms",
        {"timestamp": ts, "value": values, "seasonality_data": np.array(["{}"] * n, dtype=object)},
        STEP,
        [],
    )
    for index, flagged in ((0, range(10, 13)), (1, range(0))):
        flags = np.zeros(n, dtype=bool)
        flags[list(flagged)] = True
        internal.save_detections(
            "rooms",
            DetectorFactory.detector_id_for_config(config.detectors[index]),
            "MADDetector",
            {
                "timestamp": ts,
                "is_anomaly": flags,
                "confidence_lower": np.full(n, 90.0),
                "confidence_upper": np.full(n, 110.0),
                "value": values,
                "processed_value": values,
                "detection_metadata": np.array(
                    [json.dumps({"direction": "below", "severity": 5.0}) if f else "{}" for f in flags],
                    dtype=object,
                ),
            },
            "{}",
        )
    handle = ProjectHandle(
        project_root=tmp_path,
        project_config=ProjectConfig(name="p", default_profile="x"),
        profiles_config=None,
        internal=internal,
        profile_name=None,
        selector="*",
        metrics_by_name={c.name: (p, c) for p, c in selected},
        tables_ready=True,
    )
    listing = list_anomaly_events(handle, "all")
    assert listing["events_total"] == 1
    assert listing["events"][0]["alerted"] is True


def test_a_range_in_the_past_cuts_events_there_and_never_calls_them_still_going(
    tmp_path: Path,
) -> None:
    from detectkit.control.queries import list_anomaly_events

    h = _project(tmp_path)
    # orders breaks at 01:40-02:10; the range stops at 02:00, inside it
    cut = list_anomaly_events(h, "2026-01-01T00:00..2026-01-01T02:00", include_unalerted=True)
    orders = next(e for e in cut["events"] if e["headline"] == "orders")
    assert orders["end"] == "2026-01-01T02:00:00Z"
    assert orders["open"] is False
    # a range before the break sees nothing
    before = list_anomaly_events(h, "2026-01-01T00:00..2026-01-01T01:00", include_unalerted=True)
    assert before["events_total"] == 0


@pytest.mark.parametrize(
    "window",
    ["2026-01-01T00:00:00Z..now", "2026-01-01T01:00:00Z..2026-01-01T01:50:00Z", "2026-01-02T00:00:00Z..now"],
)
def test_the_batched_project_read_answers_what_the_per_metric_read_does(
    tmp_path: Path, monkeypatch, window: str
) -> None:
    """Three queries for the whole project, the same events as 2-3 queries per metric."""
    from detectkit.control import queries

    h = _project(tmp_path)
    batched = queries.list_anomaly_events(h, window, include_unalerted=True)
    calls: list[str] = []
    real = queries._batched_window_reads
    monkeypatch.setattr(
        queries,
        "_batched_window_reads",
        lambda *a, **k: calls.append("batched") or None,
    )
    queries.clear_events_cache()
    per_metric = queries.list_anomaly_events(h, window, include_unalerted=True)
    assert set(calls) == {"batched"}  # one call per part of the project
    assert batched == per_metric
    assert real(h.internal, [], window, queries.now_utc_naive()) is None  # nothing to read


@pytest.mark.parametrize("limit", [1, 30, 60])
def test_a_scan_in_parts_answers_what_one_read_does(tmp_path: Path, monkeypatch, limit: int) -> None:
    """The project is read in parts bounded by rows; the events don't depend on the split."""
    from detectkit.control import queries

    h = _project(tmp_path)
    window = "2026-01-01T00:00:00Z..2026-01-01T04:00:00Z"
    whole = queries.list_anomaly_events(h, window, include_unalerted=True)
    configs = [c for _p, c in h.metrics]
    series = queries._derived_series(h, h.internal, configs, window)
    assert whole["events_total"] and len(series) == 3

    parts: list[int] = []
    real = queries._batched_window_reads
    monkeypatch.setattr(
        queries,
        "_batched_window_reads",
        lambda internal, chunk, *a, **k: parts.append(len(chunk)) or real(internal, chunk, *a, **k),
    )
    monkeypatch.setattr(queries, "_SCAN_MAX_ROWS", limit)
    queries.clear_events_cache()
    h.memo.clear()
    assert queries.list_anomaly_events(h, window, include_unalerted=True) == whole
    assert sum(parts) == 3 and len(parts) > 1  # every metric once, in more than one read
    again = queries._derived_series(h, h.internal, configs, window)
    assert set(again) == set(series)
    for name, one in series.items():
        assert np.array_equal(again[name].ts, one.ts)
        assert np.array_equal(again[name].values, one.values, equal_nan=True)


def test_read_parts_are_bounded_by_rows_and_keep_the_order(tmp_path: Path, monkeypatch) -> None:
    from detectkit.control import queries

    configs = [c for _p, c in _project(tmp_path).metrics] * 4
    now = datetime(2026, 2, 1)
    day = 86400 // STEP
    monkeypatch.setattr(queries, "_SCAN_MAX_ROWS", 5 * day)
    sizes = [len(p) for p in queries._read_chunks(configs, "24h", now)]
    assert sizes == [5, 5, 2]
    assert [c for p in queries._read_chunks(configs, "24h", now) for c in p] == configs
    # a metric over the limit alone is still read, by itself
    assert {len(p) for p in queries._read_chunks(configs, "30d", now)} == {1}
    assert queries._read_chunks([], "24h", now) == []
    assert {len(p) for p in queries._read_chunks(configs, "all", now)} == {1}


def test_the_batched_read_keeps_each_metrics_own_detector_ids(tmp_path: Path) -> None:
    """A stale generation of one metric, under an id another metric uses, stays out."""
    from detectkit.control.queries import _batched_window_reads
    from detectkit.detectors.factory import DetectorFactory

    h = _project(tmp_path)
    n = 24
    ts = np.array([_ts(i) for i in range(n)]).astype("datetime64[ms]")
    h.internal.save_detections(  # a superseded generation: flagged everywhere
        "signups",
        "stale-generation",
        "MADDetector",
        {
            "timestamp": ts,
            "is_anomaly": np.ones(n, dtype=bool),
            "confidence_lower": np.full(n, 1.0),
            "confidence_upper": np.full(n, 2.0),
            "value": np.full(n, 100.0),
            "processed_value": np.full(n, 100.0),
            "detection_metadata": np.array(["{}"] * n, dtype=object),
        },
        "{}",
    )
    configs = [c for _p, c in h.metrics]
    reads = _batched_window_reads(h.internal, configs, "2026-01-01T00:00:00Z..now", datetime(2026, 2, 1))
    assert reads is not None and set(reads) == {c.name for c in configs}
    for config in configs:
        start, end, dp, rows = reads[config.name]
        assert start == datetime(2026, 1, 1) and len(dp["timestamp"]) == 24
        assert {r["detector_id"] for r in rows} == {
            DetectorFactory.detector_id_for_config(config.detectors[0])
        }
        assert all(r["timestamp"] <= end for r in rows)


def test_the_events_scan_is_reused_until_the_configs_change(tmp_path: Path, monkeypatch) -> None:
    from detectkit.control import queries

    h = _project(tmp_path)
    scans: list[str] = []
    real = queries._scan_anomaly_events
    monkeypatch.setattr(
        queries, "_scan_anomaly_events", lambda *a: scans.append(a[1]) or real(*a)
    )
    first = queries.list_anomaly_events(h, "all")
    assert queries.list_anomaly_events(h, "all") == first
    assert queries.metric_report_events(h, "orders", "all")
    assert scans == ["all"]
    queries.list_anomaly_events(h, "2026-01-01T00:00:00Z..now")
    assert scans == ["all", "2026-01-01T00:00:00Z..now"]
    # an edited metric replaces its config object: the next read scans again
    h.metrics_by_name = dict(h.metrics_by_name)
    name, (path, config) = next(iter(h.metrics_by_name.items()))
    h.metrics_by_name[name] = (path, config.model_copy())
    queries.list_anomaly_events(h, "all")
    assert scans[-1] == "all" and len(scans) == 3


def test_the_chart_payload_can_leave_the_events_line_for_later(tmp_path: Path) -> None:
    from detectkit.control.queries import metric_report_events_payload, metric_report_payload

    h = _project(tmp_path)
    full = metric_report_payload(h, "orders", "all")
    bare = metric_report_payload(h, "orders", "all", events=False)
    assert full["events"] and "events" not in bare
    assert metric_report_events_payload(h, "orders", "all")["events"] == full["events"]


def test_metric_activity_names_when_the_pipeline_last_touched_each_metric(tmp_path: Path) -> None:
    from detectkit.control.queries import metric_activity

    h = _project(tmp_path)
    assert metric_activity(h) == {"activity": {}}  # no run has taken a lock yet
    h.internal.acquire_lock("orders", "pipeline", "load", timeout_seconds=60)
    h.internal.acquire_lock("not_in_scope", "pipeline", "load", timeout_seconds=60)
    stamps = metric_activity(h)["activity"]
    assert list(stamps) == ["orders"] and stamps["orders"].endswith("Z")

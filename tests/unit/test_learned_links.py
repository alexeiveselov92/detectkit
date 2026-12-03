"""Learned co-anomaly links (RFC 0002 phase 3a): the engine, the table, dtk correlate, reads."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from detectkit.control.events import Episode
from detectkit.control.links import learn_links

T0 = datetime(2026, 1, 1)
HOUR = 7200  # the test grid: 2-hour points (fewer DuckDB inserts)
N = 30 * 12  # 30 days


def _ep(metric: str, i: int, length: int = 3, step: int = HOUR) -> Episode:
    return Episode(
        metric=metric,
        kind="anomaly",
        start=T0 + timedelta(seconds=i * step),
        end=T0 + timedelta(seconds=(i + length - 1) * step),
        interval_seconds=step,
        points=length,
    )


ONSETS = [20, 50, 85, 115, 150, 185, 220, 255, 290, 330]
LONERS = [10, 65, 100, 170, 240, 310, 350]
SPANS = {m: (T0, T0 + timedelta(seconds=(N - 1) * HOUR), HOUR) for m in ("a", "b", "c")}


def _episodes() -> list[Episode]:
    eps = []
    for i in ONSETS:
        eps += [_ep("a", i), _ep("b", i + 1)]  # b breaks an hour after a
    eps += [_ep("c", i) for i in LONERS]  # c breaks on its own
    return eps


# ── the pure engine ─────────────────────────────────────────────────────────


def test_a_pair_that_breaks_together_is_linked_both_ways_with_its_lag() -> None:
    links = {
        (lk.metric, lk.linked_metric): lk
        for lk in learn_links(_episodes(), SPANS, {}, lambda a, b: False)
    }
    assert set(links) == {("a", "b"), ("b", "a")}
    ab = links[("a", "b")]
    assert ab.share == 1.0 and ab.episodes == 10 and ab.co_episodes == 10
    assert ab.lift >= 2 and ab.p_value < 0.01
    assert ab.lag_seconds == HOUR and links[("b", "a")].lag_seconds == -HOUR


def test_links_are_deterministic() -> None:
    first = learn_links(_episodes(), SPANS, {}, lambda a, b: False)
    assert first == learn_links(_episodes(), SPANS, {}, lambda a, b: False)


def test_skipped_pairs_short_episodes_and_too_few_episodes_learn_nothing() -> None:
    assert learn_links(_episodes(), SPANS, {}, lambda a, b: True) == []
    # the alert rule needs 4 points: 3-point episodes are blips
    assert learn_links(_episodes(), SPANS, {"a": 4, "b": 4}, lambda a, b: False) == []
    few = [
        e for e in _episodes() if e.metric != "a" or e.start < T0 + timedelta(seconds=150 * HOUR)
    ]
    assert ("a", "b") not in {
        (lk.metric, lk.linked_metric) for lk in learn_links(few, SPANS, {}, lambda a, b: False)
    }


def test_no_data_episodes_never_teach_a_link() -> None:
    eps = [
        Episode(**{**e.__dict__, "kind": "no_data"}) if e.metric in ("a", "b") else e
        for e in _episodes()
    ]
    assert learn_links(eps, SPANS, {}, lambda a, b: False) == []


def test_mixed_intervals_use_the_finer_grid() -> None:
    eps = [e for e in _episodes() if e.metric == "a"]
    eps += [_ep("b", 12 * (i + 1), length=24, step=600) for i in ONSETS]  # 10-min metric
    spans = {**SPANS, "b": (T0, T0 + timedelta(seconds=(N - 1) * HOUR), 600)}
    pairs = {
        (lk.metric, lk.linked_metric) for lk in learn_links(eps, spans, {}, lambda a, b: False)
    }
    assert ("a", "b") in pairs


# ── the project: DuckDB state, the table, the reads, the command ───────────

duckdb = pytest.importorskip("duckdb")


def _write_project(root: Path, *, learned_links: bool) -> None:
    (root / "metrics").mkdir()
    project: dict[str, Any] = {"name": "p", "default_profile": "local"}
    if learned_links:
        project["correlation"] = {"learned_links": True}
    (root / "detectkit_project.yml").write_text(yaml.safe_dump(project))
    (root / "profiles.yml").write_text(
        yaml.safe_dump(
            {
                "default_profile": "local",
                "profiles": {"local": {"type": "duckdb", "path": str(root / "state.duckdb")}},
            }
        )
    )
    specs: dict[str, dict[str, Any] | None] = {
        "a": {"measure": "a"},
        "a__x": {"measure": "a", "slice": {"k": "x"}},  # a's slice: breaks with a, never learned
        "b": None,
        "c": None,
    }
    for name, lineage in specs.items():
        body: dict[str, Any] = {
            "name": name,
            "interval": "2h",
            "query": f"SELECT 1 FROM raw.{name}",
            "detectors": [{"type": "mad", "params": {"threshold": 3.0}}],
            "alerting": [{"channels": ["c"], "consecutive_anomalies": 2}],
        }
        if lineage:
            body["lineage"] = lineage
        (root / "metrics" / f"{name}.yml").write_text(yaml.safe_dump(body))


def _store(root: Path) -> None:
    from detectkit.cli.commands.run import select_metrics
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager
    from detectkit.detectors.factory import DetectorFactory

    db = DuckDBDatabaseManager(path=str(root / "state.duckdb"))
    internal = InternalTablesManager(db)
    internal.ensure_tables()
    ts = np.array([np.datetime64(T0 + timedelta(seconds=i * HOUR), "ms") for i in range(N)])
    broken = {"a": ONSETS, "a__x": ONSETS, "b": [i + 1 for i in ONSETS], "c": LONERS}
    for _path, config in select_metrics("*", root):
        values = np.full(N, 100.0)
        flags = np.zeros(N, dtype=bool)
        for i in broken[config.name]:
            values[i : i + 3] = 40.0
            flags[i : i + 3] = True
        internal.save_datapoints(
            config.name,
            {
                "timestamp": ts,
                "value": values,
                "seasonality_data": np.array(["{}"] * N, dtype=object),
            },
            HOUR,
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
                "confidence_lower": np.full(N, 90.0),
                "confidence_upper": np.full(N, 110.0),
                "value": values,
                "processed_value": values,
                "detection_metadata": meta,
            },
            "{}",
        )
    db.close()


def _handle(root: Path):
    from detectkit.control.project import load_project

    return load_project(project_root=root, selector="*", profile=None)


def _correlate(root: Path, monkeypatch: pytest.MonkeyPatch, *args: str):
    from click.testing import CliRunner

    from detectkit.cli.main import cli

    monkeypatch.chdir(root)
    try:
        runner = CliRunner(mix_stderr=False)  # click < 8.2 mixes stderr into stdout
    except TypeError:
        runner = CliRunner()
    return runner.invoke(cli, ["correlate", *args])


@pytest.fixture(scope="module")
def _stored(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("links_template")
    _write_project(root, learned_links=False)
    _store(root)  # a few seconds of DuckDB inserts: done once per module
    return root


@pytest.fixture()
def project(_stored: Path, tmp_path: Path) -> Path:
    import shutil

    root = tmp_path / "p"
    shutil.copytree(_stored, root)
    profiles = yaml.safe_load((root / "profiles.yml").read_text())
    profiles["profiles"]["local"]["path"] = str(root / "state.duckdb")
    (root / "profiles.yml").write_text(yaml.safe_dump(profiles))
    return root


def test_dtk_correlate_learns_writes_and_replaces(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dry = _correlate(project, monkeypatch, "--window", "all", "--dry-run", "--json")
    assert dry.exit_code == 0, dry.output
    out = json.loads(dry.stdout)
    assert out["written"] is False and out["metrics_scanned"] == 4
    pairs = {(lk["metric"], lk["linked_metric"]) for lk in out["links"]}
    # a↔b and a__x↔b learned; a↔a__x is one family; c is alone
    assert pairs == {("a", "b"), ("b", "a"), ("a__x", "b"), ("b", "a__x")}

    run = _correlate(project, monkeypatch, "--window", "all")
    assert run.exit_code == 0, run.output
    text = run.output + (run.stderr if run.stderr_bytes is not None else "")
    assert "Wrote 4 link(s)" in text and "learned_links: true" in text

    from detectkit.control.queries import get_related_metrics

    h = _handle(project)
    learned = get_related_metrics(h, "a")["learned"]
    assert [(x["metric"], x["direction"]) for x in learned] == [("b", "in"), ("b", "out")]
    assert learned[1]["lag_seconds"] == HOUR and learned[1]["co_episodes"] == 10
    assert get_related_metrics(h, "c")["learned"] == []
    h.internal._manager.close()

    # a rerun replaces the set: a link that no longer holds disappears
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager

    db = DuckDBDatabaseManager(path=str(project / "state.duckdb"))
    internal = InternalTablesManager(db)
    internal.replace_metric_links([])
    assert internal.load_metric_links() == []
    db.close()


def test_events_use_learned_links_only_when_the_project_opts_in(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from detectkit.control.queries import get_anomaly_event, list_anomaly_events

    assert _correlate(project, monkeypatch, "--window", "all").exit_code == 0

    h = _handle(project)
    events = list_anomaly_events(h, "all", limit=500)["events"]
    family = [e for e in events if e["headline"] == "a"]
    assert family and all({m["metric"] for m in e["members"]} == {"a", "a__x"} for e in family)
    assert all("b" in e["also_anomalous"] for e in family)
    h.internal._manager.close()

    cfg = yaml.safe_load((project / "detectkit_project.yml").read_text())
    cfg["correlation"] = {"learned_links": True}
    (project / "detectkit_project.yml").write_text(yaml.safe_dump(cfg))
    h = _handle(project)
    events = list_anomaly_events(h, "all", limit=500)["events"]
    joined = [e for e in events if e["headline"] == "a"]
    assert joined and all(
        {m["metric"]: m["role"] for m in e["members"]}
        == {"a": "headline", "a__x": "slice", "b": "co_anomaly"}
        for e in joined
    )
    full = get_anomaly_event(h, joined[0]["id"], "all")
    reasons = {frozenset({e["a"], e["b"]}): e for e in full["edges"]}
    co = reasons[frozenset({"a", "b"})]
    assert co["reason"] == "co_anomaly" and co["lift"] >= 2
    h.internal._manager.close()


def test_dtk_correlate_refuses_an_empty_window_and_bad_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_project(tmp_path, learned_links=False)
    empty = _correlate(tmp_path, monkeypatch)
    assert empty.exit_code == 1
    assert "nothing to learn" in empty.output + (
        empty.stderr if empty.stderr_bytes is not None else ""
    )
    assert _correlate(tmp_path, monkeypatch, "--window", "1y").exit_code == 2


def test_ensure_tables_never_creates_the_links_table(tmp_path: Path) -> None:
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager

    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    assert internal.links_table_exists() is False
    assert internal.load_metric_links() == []
    internal.ensure_links_table()
    assert internal.links_table_exists() is True

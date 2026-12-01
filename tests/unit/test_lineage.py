"""Metric lineage (RFC 0002 phase 1): the block, family validation, relations, sources."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from click.testing import CliRunner
from pydantic import ValidationError

from detectkit.cli.commands.run import select_metrics
from detectkit.cli.main import cli
from detectkit.config.lineage import (
    LineageConfig,
    build_families,
    check_lineage,
    lineage_report,
    lineage_required,
    structural_relations,
)
from detectkit.config.metric_config import MetricConfig
from detectkit.config.project_config import ProjectConfig
from detectkit.config.validator import validate_project_metrics
from detectkit.detectors.factory import DetectorFactory
from detectkit.orchestration.task_manager._types import make_alert_config_id


def _metric(name: str, lineage: dict[str, Any] | None = None, **extra: Any) -> MetricConfig:
    body: dict[str, Any] = {
        "name": name,
        "interval": "10min",
        "query": "SELECT 1",
        "detectors": [{"type": "mad", "params": {"threshold": 3.0}}],
        "alerting": [{"channels": ["c"], "consecutive_anomalies": 2}],
        **extra,
    }
    if lineage is not None:
        body["lineage"] = lineage
    return MetricConfig(**body)


def _pairs(*configs: MetricConfig) -> list[tuple[Path, MetricConfig]]:
    return [(Path(f"metrics/{c.name}.yml"), c) for c in configs]


# ── the block ───────────────────────────────────────────────────────────────


def test_measure_and_slice_parse_with_scalars_as_text() -> None:
    lin = LineageConfig(measure=" purchases ", slice={"provider": "a", "tier": 2})
    assert lin.measure == "purchases"
    assert lin.slice == {"provider": "a", "tier": "2"}
    assert lin.family == "purchases"
    assert lin.to_public() == {"measure": "purchases", "slice": {"provider": "a", "tier": "2"}}


def test_ratio_parses_and_joins_its_numerator_family() -> None:
    lin = LineageConfig(ratio={"numerator": "sessions", "denominator": "users"})
    assert lin.family == "sessions"
    assert lin.to_public() == {"ratio": {"numerator": "sessions", "denominator": "users"}}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"measure": "a", "ratio": {"numerator": "a", "denominator": "b"}},
        {"ratio": {"numerator": "a", "denominator": "b"}, "slice": {"x": "y"}},
        {"measure": ""},
        {"measure": "a", "slice": {"": "y"}},
        {"measure": "a", "slice": {"x": None}},
        {"measure": "a", "slice": ["x"]},
        {"measure": "a", "unknown": 1},
        {"ratio": {"numerator": "a"}},
    ],
)
def test_malformed_lineage_is_refused(body: dict) -> None:
    with pytest.raises(ValidationError):
        LineageConfig(**body)


def test_lineage_is_metadata_ids_do_not_change() -> None:
    plain = _metric("m")
    declared = _metric("m", {"measure": "m", "slice": {"region": "x"}})
    assert plain.lineage is None and declared.lineage is not None
    det_ids = [
        DetectorFactory.detector_id_for_config(c.detectors[0]) for c in (plain, declared)
    ]
    assert det_ids[0] == det_ids[1]
    assert make_alert_config_id(plain.alerting[0]) == make_alert_config_id(declared.alerting[0])


def test_project_lineage_policy() -> None:
    assert ProjectConfig(name="p", default_profile="x").lineage == "optional"
    assert ProjectConfig(name="p", default_profile="x", lineage="required").lineage == "required"
    with pytest.raises(ValidationError):
        ProjectConfig(name="p", default_profile="x", lineage="sometimes")


# ── validation ──────────────────────────────────────────────────────────────


def test_a_valid_family_passes() -> None:
    pairs = _pairs(
        _metric("purchases", {"measure": "purchases"}),
        _metric("purchases__a", {"measure": "purchases", "slice": {"provider": "a"}}),
        _metric("purchases__b", {"measure": "purchases", "slice": {"provider": "b"}}),
        _metric("plain"),
    )
    report = lineage_report(pairs)
    assert report.errors == [] and report.warnings == []
    check_lineage(pairs)  # no raise


def test_duplicate_definition_is_an_error() -> None:
    pairs = _pairs(
        _metric("purchases__a", {"measure": "purchases", "slice": {"provider": "a"}}),
        _metric("purchases_a_copy", {"measure": "purchases", "slice": {"provider": "a"}}),
    )
    with pytest.raises(ValueError, match="duplicate lineage.*purchases__a.*purchases_a_copy"):
        check_lineage(pairs)


def test_two_totals_of_one_measure_are_duplicates() -> None:
    report = lineage_report(_pairs(_metric("a", {"measure": "m"}), _metric("b", {"measure": "m"})))
    assert len(report.errors) == 1 and "the total" in report.errors[0]


def test_a_slice_key_spelled_two_ways_is_an_error() -> None:
    report = lineage_report(
        _pairs(
            _metric("s1", {"measure": "sessions", "slice": {"region": "x"}}),
            _metric("s2", {"measure": "sessions", "slice": {"Region": "y"}}),
        )
    )
    assert any("spells one slice dimension 2 ways" in e for e in report.errors)


def test_a_slice_value_spelled_two_ways_is_an_error() -> None:
    report = lineage_report(
        _pairs(
            _metric("s1", {"measure": "sessions", "slice": {"region": "eu-west"}}),
            _metric("s2", {"measure": "sessions", "slice": {"region": "EU_West", "os": "ios"}}),
        )
    )
    assert any("one value spelled 2 ways" in e for e in report.errors)


def test_a_ratio_over_an_undeclared_measure_warns() -> None:
    report = lineage_report(
        _pairs(_metric("per_user", {"ratio": {"numerator": "sessions", "denominator": "users"}}))
    )
    assert report.errors == []
    assert len(report.warnings) == 2


def test_required_refuses_a_metric_without_lineage() -> None:
    pairs = _pairs(_metric("declared", {"measure": "declared"}), _metric("bare"))
    assert lineage_report(pairs).errors == []
    errors = lineage_report(pairs, required=True).errors
    assert len(errors) == 1 and "'bare'" in errors[0] and "lineage: required" in errors[0]


# ── project load ────────────────────────────────────────────────────────────


def _project(root: Path, metrics: dict[str, dict | None], *, required: bool = False) -> Path:
    (root / "metrics").mkdir(parents=True)
    project: dict[str, Any] = {"name": "p", "default_profile": "x"}
    if required:
        project["lineage"] = "required"
    (root / "detectkit_project.yml").write_text(yaml.safe_dump(project), encoding="utf-8")
    for name, lineage in metrics.items():
        body: dict[str, Any] = {
            "name": name,
            "interval": "10min",
            "query": f"SELECT ts AS timestamp, v AS value FROM raw.{name.split('__')[0]}",
            "detectors": [{"type": "mad"}],
        }
        if lineage is not None:
            body["lineage"] = lineage
        (root / "metrics" / f"{name}.yml").write_text(yaml.safe_dump(body), encoding="utf-8")
    return root


def test_project_load_refuses_duplicates(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {"a": {"measure": "m", "slice": {"k": "v"}}, "b": {"measure": "m", "slice": {"k": "v"}}},
    )
    with pytest.raises(ValueError, match="duplicate lineage"):
        select_metrics("*", root)
    with pytest.raises(ValueError, match="duplicate lineage"):
        validate_project_metrics(root)


def test_project_load_honours_required(tmp_path: Path) -> None:
    root = _project(tmp_path, {"a": {"measure": "a"}, "b": None}, required=True)
    assert lineage_required(root) is True
    with pytest.raises(ValueError, match="lineage: required"):
        select_metrics("*", root)
    assert [c.name for _p, c in select_metrics("a", root)] == ["a"]  # only what is loaded


def test_projects_without_lineage_load_as_before(tmp_path: Path) -> None:
    root = _project(tmp_path, {"a": None, "b": None})
    assert lineage_required(root) is False
    assert sorted(c.name for _p, c in select_metrics("*", root)) == ["a", "b"]


# ── relations ───────────────────────────────────────────────────────────────


def _family() -> list[MetricConfig]:
    return [
        _metric("sessions", {"measure": "sessions"}),
        _metric("sessions__eu", {"measure": "sessions", "slice": {"region": "eu"}}),
        _metric("sessions__us", {"measure": "sessions", "slice": {"region": "us"}}),
        _metric("sessions__eu_ios", {"measure": "sessions", "slice": {"region": "eu", "os": "ios"}}),
        _metric("per_user", {"ratio": {"numerator": "sessions", "denominator": "users"}}),
        _metric("rooms", {"measure": "rooms"}),
        _metric("bare"),
    ]


def _rel(name: str) -> dict[str, str]:
    return {r["metric"]: r["relation"] for r in structural_relations(name, _family())}


def test_relations_from_a_middle_slice() -> None:
    assert _rel("sessions__eu") == {
        "sessions": "total",
        "sessions__us": "sibling",
        "sessions__eu_ios": "slice",
        "per_user": "ratio",
    }


def test_relations_from_the_total_and_a_leaf() -> None:
    assert _rel("sessions") == {
        "sessions__eu": "slice",
        "sessions__us": "slice",
        "sessions__eu_ios": "slice",
        "per_user": "ratio",
    }
    assert _rel("sessions__eu_ios") == {
        "sessions": "total",
        "sessions__eu": "parent",
        "sessions__us": "sibling",
        "per_user": "ratio",
    }


def test_relations_of_a_ratio_and_of_unrelated_metrics() -> None:
    rel = structural_relations("per_user", _family())
    assert {r["metric"] for r in rel} == {
        "sessions",
        "sessions__eu",
        "sessions__us",
        "sessions__eu_ios",
    }
    assert {r["relation"] for r in rel} == {"part"} and {r["role"] for r in rel} == {"numerator"}
    assert _rel("rooms") == {} and _rel("bare") == {}


def test_build_families() -> None:
    fams = build_families(_family())
    assert list(fams) == ["sessions", "users", "rooms"]
    assert fams["users"].members == {} and fams["users"].ratios == {"per_user": "denominator"}


# ── source tables ───────────────────────────────────────────────────────────


def test_source_tables_from_sql() -> None:
    pytest.importorskip("sqlglot")
    from detectkit.semantic.sources import SourcesUnavailable, source_tables

    sql = """
        WITH recent AS (SELECT * FROM events.purchases WHERE ts > '{{ dtk_start_time }}')
        SELECT toStartOfInterval(ts, INTERVAL {{ interval_seconds }} SECOND) AS timestamp,
               count(*) AS value
        FROM recent GLOBAL ALL LEFT JOIN dims.calendar USING ts
        {% if extra %}WHERE x = 1{% endif %}
        GROUP BY timestamp
    """
    assert source_tables(sql, "clickhouse") == ["dims.calendar", "events.purchases"]
    with pytest.raises(SourcesUnavailable):
        source_tables("SELECT FROM WHERE (", "clickhouse")


# ── get_related_metrics + dtk lineage ───────────────────────────────────────


def _handle(root: Path):
    from detectkit.control.project import ProjectHandle

    selected = select_metrics("*", root)
    return ProjectHandle(
        project_root=root,
        project_config=ProjectConfig(name="p", default_profile="x"),
        profiles_config=None,
        internal=None,
        profile_name=None,
        selector="*",
        metrics_by_name={c.name: (p, c) for p, c in selected},
        tables_ready=False,
    )


def test_get_related_metrics(tmp_path: Path) -> None:
    pytest.importorskip("sqlglot")
    from detectkit.control.queries import get_related_metrics, get_metric, list_metrics

    root = _project(
        tmp_path,
        {
            "purchases": {"measure": "purchases"},
            "purchases__a": {"measure": "purchases", "slice": {"provider": "a"}},
            "rooms": None,
            "rooms__copy": None,  # reads raw.rooms too
        },
    )
    h = _handle(root)
    rel = get_related_metrics(h, "purchases__a")
    assert rel["lineage"] == {"measure": "purchases", "slice": {"provider": "a"}}
    assert rel["structural"] == [
        {"metric": "purchases", "relation": "total", "measure": "purchases", "slice": {}}
    ]
    assert rel["sources"] == ["raw.purchases"] and rel["sources_error"] is None
    assert rel["same_source"] == [{"metric": "purchases", "tables": ["raw.purchases"]}]
    assert get_related_metrics(h, "rooms")["same_source"] == [
        {"metric": "rooms__copy", "tables": ["raw.rooms"]}
    ]
    assert get_metric(h, "purchases__a")["lineage"] == rel["lineage"]
    rows = {r["name"]: r["lineage"] for r in list_metrics(h)["metrics"]}
    assert rows["rooms"] is None and rows["purchases"] == {"measure": "purchases", "slice": {}}


def test_a_table_most_metrics_read_is_not_a_common_cause(tmp_path: Path) -> None:
    pytest.importorskip("sqlglot")
    from detectkit.control.queries import get_related_metrics

    root = _project(tmp_path, {f"m{i}": None for i in range(5)})
    for path in (root / "metrics").glob("*.yml"):
        body = yaml.safe_load(path.read_text())
        body["query"] = f"SELECT * FROM raw.{body['name']} JOIN dims.calendar USING ts"
        path.write_text(yaml.safe_dump(body))
    rel = get_related_metrics(_handle(root), "m0")
    assert rel["shared_tables"] == ["dims.calendar"]
    assert rel["same_source"] == []


def test_dtk_lineage_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _project(
        tmp_path,
        {
            "purchases": {"measure": "purchases"},
            "purchases__a": {"measure": "purchases", "slice": {"provider": "a"}},
            "bare": None,
        },
    )
    monkeypatch.chdir(root)
    res = CliRunner().invoke(cli, ["lineage"])
    assert res.exit_code == 0, res.output
    assert "measure purchases" in res.output and "no lineage declared (1)" in res.output
    out = json.loads(CliRunner().invoke(cli, ["lineage", "--json"]).output)
    assert out["undeclared"] == ["bare"] and out["errors"] == []
    assert out["families"][0]["members"][0] == {"metric": "purchases", "slice": {}}

    (root / "detectkit_project.yml").write_text(
        yaml.safe_dump({"name": "p", "default_profile": "x", "lineage": "required"})
    )
    res = CliRunner().invoke(cli, ["lineage"])
    assert res.exit_code == 1 and "'bare'" in res.output


def test_dtk_lineage_outside_a_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(cli, ["lineage"]).exit_code == 2

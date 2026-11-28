"""Tests for alert suppression and incident labels as proposals (RFC 0001 phase 3c)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from detectkit.control import proposals
from detectkit.control.errors import ConflictError, InvalidRequestError
from detectkit.control.jobs import JobManager
from detectkit.control.yaml_patch import set_suppress_until

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
httpx = pytest.importorskip("httpx")

from tests.unit.test_serve_proposals import (  # noqa: E402
    ALICE,
    FakeGitHub,
    _call,
    _project,
    _store,
    endpoint,  # noqa: F401 - the fixture
)

WITH_ALERTING = """# the orders metric
name: orders   # keep this name
interval: 1h
query: |
  SELECT 1
alerting:
  - channels: [slack]   # main channel
    consecutive_anomalies: 2
  - channels:
      - pager
    suppress_until: "2020-01-01"
    template: |
      custom body
"""

LABELS = """metric: orders
incidents:
  - {start: "2026-05-02 14:00:00", end: "2026-05-02 16:30:00", label: outage}
  - {at: "2026-05-03 09:00:00"}
"""


# ── the text patch ──────────────────────────────────────────────────────────


def test_suppress_patch_keeps_comments_and_touches_only_the_blocks() -> None:
    out, kept = set_suppress_until(WITH_ALERTING, "2026-12-01 10:00:00")
    assert kept is True
    assert "# the orders metric" in out and "# main channel" in out and "# keep this name" in out
    data = yaml.safe_load(out)
    assert [b["suppress_until"] for b in data["alerting"]] == ["2026-12-01 10:00:00"] * 2
    assert data["alerting"][1]["template"] == "custom body\n"
    # exactly one line added (block 1) and one value replaced (block 2)
    before, after = WITH_ALERTING.splitlines(), out.splitlines()
    assert len(after) == len(before) + 1


def test_suppress_patch_nested_form_and_flow_fallback() -> None:
    nested = "metric:\n  name: m\n  interval: 1h\n  query: x\n  alerting:\n    - channels:\n        - a\n"
    out, kept = set_suppress_until(nested, "2026-12-01")
    assert kept and yaml.safe_load(out)["metric"]["alerting"][0]["suppress_until"] == "2026-12-01"
    flow = "name: m\ninterval: 1h\nquery: |\n  SELECT 1\n  FROM t\nalerting: [{channels: [a]}]\n"
    out, kept = set_suppress_until(flow, "2026-12-01")
    assert kept is False
    assert "query: |" in out  # the fallback re-emit keeps multi-line strings readable
    assert yaml.safe_load(out)["alerting"][0]["suppress_until"] == "2026-12-01"
    with pytest.raises(ValueError, match="no alerting"):
        set_suppress_until("name: m\ninterval: 1h\nquery: x\n", "2026-12-01")


# ── planning ────────────────────────────────────────────────────────────────


def _local(tmp_path: Path):
    project = _project(tmp_path)
    (tmp_path / "metrics" / "orders.yml").write_text(WITH_ALERTING, encoding="utf-8")
    from detectkit.cli.commands.run import select_metrics

    project.replace_metrics(select_metrics("*", tmp_path))
    return project, proposals.LocalStore(lambda _p: JobManager())


def test_plan_suppress_validates_the_deadline(tmp_path: Path) -> None:
    project, store = _local(tmp_path)
    with pytest.raises(InvalidRequestError, match="suppress_until must be"):
        proposals.plan_suppress(project, store, "orders", "next tuesday")
    with pytest.raises(InvalidRequestError, match="'until'"):
        proposals.plan_suppress(project, store, "orders", "")
    change, kept = proposals.plan_suppress(project, store, "orders", "2026-12-01")
    assert kept and change.summary == "suppress alerts for orders until 2026-12-01 UTC"
    store.submit(project, change, ALICE)
    assert "# main channel" in (tmp_path / "metrics" / "orders.yml").read_text()


def test_plan_labels_validates_and_versions(tmp_path: Path) -> None:
    project, store = _local(tmp_path)
    with pytest.raises(InvalidRequestError, match="invalid incident labels"):
        proposals.plan_labels(project, store, "orders", "incidents: [{start: nope}]")
    with pytest.raises(InvalidRequestError, match="not 'orders'"):
        proposals.plan_labels(project, store, "orders", "metric: other\nincidents: []")
    with pytest.raises(InvalidRequestError, match="no incidents"):
        proposals.plan_labels(project, store, "orders", "incidents: []")
    change = proposals.plan_labels(project, store, "orders", LABELS, "Q4 review")
    assert change.kind == "add_file"
    assert change.path.startswith("incidents/orders/orders-q4-review-") and change.path.endswith(
        ".yml"
    )
    assert change.summary == "label 2 incident(s) for orders"
    store.submit(project, change, ALICE)
    assert (tmp_path / change.path).read_text() == LABELS
    with pytest.raises(ConflictError):
        store.submit(project, change, ALICE)


def test_github_labels_and_suppression_branches(tmp_path: Path) -> None:
    project = _project(tmp_path)
    fake = FakeGitHub({"metrics/orders.yml": WITH_ALERTING})
    store = _store(fake)
    labels = store.submit(project, proposals.plan_labels(project, store, "orders", LABELS), ALICE)
    assert labels["branch"].startswith("dtk/labels-orders-")
    assert any(p.startswith("incidents/orders/") for p in fake.branches[labels["branch"]])
    change, _kept = proposals.plan_suppress(project, store, "orders", "2026-12-01")
    sup = store.submit(project, change, ALICE)
    assert sup["branch"].startswith("dtk/suppress-orders-")
    assert 'suppress_until: "2026-12-01"' in fake.branches[sup["branch"]]["metrics/orders.yml"]
    assert "suppress alerts for orders until 2026-12-01 UTC" in fake.pulls[-1]["title"]


# ── end to end ──────────────────────────────────────────────────────────────


def test_suppress_two_steps_bound_to_the_deadline(endpoint, tmp_path: Path) -> None:  # noqa: F811
    fake = FakeGitHub({"metrics/orders.yml": WITH_ALERTING})
    client, _internal = endpoint("pr", fake)
    with client:
        denied = _call(
            client,
            "preview_suppress_alerts",
            {"metric": "orders", "until": "2026-12-01"},
            "ed@example.com",
        )
        assert denied["isError"] and "operator" in denied["content"][0]["text"]
        preview = _call(
            client,
            "preview_suppress_alerts",
            {"metric": "orders", "until": "2026-12-01"},
            "ad@example.com",
        )["structuredContent"]
        assert preview["layout_kept"] is True and "suppress_until" in preview["proposed_yaml"]
        other_deadline = _call(
            client,
            "suppress_alerts",
            {"metric": "orders", "until": "2027-01-01", "confirmation": preview["confirmation"]},
            "ad@example.com",
        )
        assert other_deadline["isError"] and "different" in other_deadline["content"][0]["text"]
        ok = _call(
            client,
            "suppress_alerts",
            {"metric": "orders", "until": "2026-12-01", "confirmation": preview["confirmation"]},
            "ad@example.com",
        )
        assert ok["isError"] is False and ok["structuredContent"]["pull_request"]


def test_any_identified_person_may_label(endpoint, tmp_path: Path) -> None:  # noqa: F811
    client, _internal = endpoint("local")
    with client:
        anon = _call(
            client, "save_incident_labels", {"metric": "orders", "labels_yaml": LABELS}, None
        )
        assert anon["isError"] and "no identity" in anon["content"][0]["text"]
        ok = _call(
            client,
            "save_incident_labels",
            {"metric": "orders", "labels_yaml": LABELS},
            "someone@example.com",
        )
        assert ok["isError"] is False, ok["content"][0]["text"]
    assert list((tmp_path / "incidents" / "orders").glob("orders-*.yml"))

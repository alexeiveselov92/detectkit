"""Tests for ``dtk serve``'s ``/api/v1`` (RFC 0001 phase 4a): the read-only JSON API.

Driven in-process through Starlette's ``TestClient`` over a real in-memory DuckDB
state database seeded through the internal-tables API. The contract under test:
every route answers exactly what the matching control-layer query returns (the
same data the hosted MCP read tools serve), behind the same bearer, with strict
query strings, typed error statuses and no write path.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from starlette.testclient import TestClient  # noqa: E402

import detectkit.control.commands as control_commands  # noqa: E402
from detectkit.cli.commands.run import select_metrics  # noqa: E402
from detectkit.config.project_config import ProjectConfig  # noqa: E402
from detectkit.control import queries
from detectkit.control.relations_map import get_metric_relations  # noqa: E402
from detectkit.control.project import ProjectHandle  # noqa: E402
from detectkit.control.registry import ProjectRegistry  # noqa: E402
from detectkit.database.duckdb_manager import DuckDBDatabaseManager  # noqa: E402
from detectkit.database.internal_tables import InternalTablesManager  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402
from detectkit.utils.datetime_utils import now_utc_naive  # noqa: E402

TOKEN = "api-s3cret"
HEADER = "X-User-Email"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
EDITOR = "ed@example.com"
INTERVAL = 600


def _write_metric(metrics_dir: Path, name: str) -> None:
    body: dict[str, Any] = {
        "name": name,
        "interval": INTERVAL,
        "query": "SELECT timestamp, value FROM x",
        "detectors": [{"type": "mad", "params": {"threshold": 3.0}}],
        "alerting": [{"channels": ["c"], "min_detectors": 1, "consecutive_anomalies": 1}],
    }
    (metrics_dir / f"{name}.yml").write_text(
        "# a comment the source route keeps\n" + yaml.safe_dump(body, sort_keys=False),
        encoding="utf-8",
    )


def _seed(internal: InternalTablesManager, metric: str, n: int = 12, anomaly: int = 8) -> None:
    base = np.datetime64("2026-01-01T00:00:00", "ms")
    ts = (base + np.arange(n) * np.timedelta64(INTERVAL, "s")).astype("datetime64[ms]")
    values = np.array([10.0 + i for i in range(n)])
    values[anomaly] = 999.0
    internal.save_datapoints(
        metric,
        {"timestamp": ts, "value": values, "seasonality_data": np.array(["{}"] * n, dtype=object)},
        INTERVAL,
        [],
    )
    flags = np.zeros(n, dtype=bool)
    flags[anomaly] = True
    meta = np.array(["{}"] * n, dtype=object)
    meta[anomaly] = json.dumps({"direction": "above", "severity": 5.0})
    internal.save_detections(
        metric,
        "det1",
        "MADDetector",
        {
            "timestamp": ts,
            "is_anomaly": flags,
            "confidence_lower": values - 5.0,
            "confidence_upper": values + 5.0,
            "value": values,
            "processed_value": values,
            "detection_metadata": meta,
        },
        "{}",
    )


def _handle(root: Path, name: str, internal: InternalTablesManager | None) -> ProjectHandle:
    (root / "metrics").mkdir(parents=True)
    (root / "detectkit_project.yml").write_text(f"name: {name}\n", encoding="utf-8")
    for metric in ("orders", "signups"):
        _write_metric(root / "metrics", metric)
    selected = select_metrics("*", root)
    return ProjectHandle(
        project_root=root,
        project_config=ProjectConfig(name=name, default_profile="p"),
        profiles_config=None,
        internal=internal,
        profile_name=None,
        selector="*",
        metrics_by_name={c.name: (p, c) for p, c in selected},
        tables_ready=internal is not None,
    )


@pytest.fixture()
def api(tmp_path: Path):
    """Two projects: ``alpha`` with a seeded state database, ``beta`` with none yet."""
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    _seed(internal, "orders")
    alpha = _handle(tmp_path / "a", "alpha", internal)
    beta = _handle(tmp_path / "b", "beta", None)
    settings = ServeSettings(projects=(tmp_path,), token=TOKEN, identity_header=HEADER)
    log: list[str] = []
    with TestClient(build_app(ProjectRegistry([alpha, beta]), settings, log=log.append)) as c:
        yield c, alpha, log


@pytest.fixture()
def frozen_clock(monkeypatch) -> datetime:
    """Stop the wall clock for every loaded ``detectkit`` module.

    A route and its control query each read ``now_utc_naive()``. Anything derived from
    it (``lag_seconds``, ``generated_at``, a health reason rounded to 0.1 h) differs
    whenever the two calls straddle a tick, so the parity test compares under one
    instant instead of stripping the fields it knows about.
    """
    frozen = now_utc_naive()
    for name, module in list(sys.modules.items()):
        if name.startswith("detectkit") and getattr(module, "now_utc_naive", None) is not None:
            monkeypatch.setattr(module, "now_utc_naive", lambda: frozen)
    return frozen


def _get(client: TestClient, path: str, **headers: str):
    return client.get(path, headers={**AUTH, **headers})


# ── auth + shape ────────────────────────────────────────────────────────────


def test_the_api_needs_the_bearer_and_health_does_not(api) -> None:
    client, _alpha, _log = api
    resp = client.get("/api/v1/projects")
    assert resp.status_code == 401 and "www-authenticate" in resp.headers
    assert client.get("/api/v1/projects", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_projects_lists_every_project_and_identity_is_logged(api) -> None:
    client, _alpha, log = api
    resp = _get(client, "/api/v1/projects", **{HEADER: "rd@example.com"})
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert [p["name"] for p in body["projects"]] == ["alpha", "beta"]
    assert body["default_project"] is None
    assert "  [serve] GET /api/v1/projects actor=rd@example.com" in log
    _get(client, "/api/v1/projects")
    assert log[-1].endswith("actor=anonymous")


# ── parity with the control layer (= the MCP read tools) ────────────────────


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api/v1/projects/alpha", lambda h: queries.get_server_info(h)),
        (
            "/api/v1/projects/alpha/status?window=all&limit=10",
            lambda h: queries.get_project_status(h, "all", "*", 10),
        ),
        ("/api/v1/projects/alpha/metrics", lambda h: queries.list_metrics(h, "*")),
        (
            "/api/v1/projects/alpha/metrics?selector=signups",
            lambda h: queries.list_metrics(h, "signups"),
        ),
        ("/api/v1/projects/alpha/metrics/orders", lambda h: queries.get_metric(h, "orders")),
        (
            "/api/v1/projects/alpha/metrics/orders/status?window=all",
            lambda h: queries.get_metric_status(h, "orders", "all"),
        ),
        (
            "/api/v1/projects/alpha/metrics/orders/datapoints?limit=5&from=2026-01-01T00:30:00Z",
            lambda h: queries.query_datapoints(h, "orders", "2026-01-01T00:30:00Z", None, 5),
        ),
        (
            "/api/v1/projects/alpha/metrics/orders/detections?anomalies_only=true",
            lambda h: queries.query_detections(h, "orders", None, None, None, True, 1000),
        ),
        (
            "/api/v1/projects/alpha/metrics/orders/alerts",
            lambda h: queries.replay_alerts(h, "orders", None, None),
        ),
        (
            "/api/v1/projects/alpha/metrics/orders/autotune-runs?include_decision_log=1",
            lambda h: queries.get_autotune_history(h, "orders", 5, True),
        ),
        (
            "/api/v1/projects/alpha/metrics/orders/incidents",
            lambda h: queries.get_incidents(h, "orders"),
        ),
        (
            "/api/v1/projects/alpha/metrics/orders/related",
            lambda h: queries.get_related_metrics(h, "orders"),
        ),
        (
            "/api/v1/projects/alpha/events?window=all&include_unalerted=true",
            lambda h: queries.list_anomaly_events(h, "all", "*", 50, False, True),
        ),
        (
            "/api/v1/projects/alpha/relations",
            lambda h: get_metric_relations(h, False),
        ),
        (
            "/api/v1/projects/alpha/relations?derived=true",
            lambda h: get_metric_relations(h, True),
        ),
    ],
)
def test_each_route_answers_what_its_control_query_returns(
    api, frozen_clock, path, expected
) -> None:
    client, alpha, _log = api
    resp = _get(client, path)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/json"
    want = json.loads(json.dumps(expected(alpha)))
    assert resp.json() == want


def test_detections_and_alerts_carry_the_seeded_anomaly(api) -> None:
    client, _alpha, _log = api
    dets = _get(client, "/api/v1/projects/alpha/metrics/orders/detections?anomalies_only=true")
    rows = dets.json()["detections"]
    assert len(rows) == 1 and rows[0]["timestamp"] == "2026-01-01T01:20:00Z"
    alerts = _get(client, "/api/v1/projects/alpha/metrics/orders/alerts").json()
    assert any(e["kind"] == "anomaly" for e in alerts["events"])


def test_source_returns_the_verbatim_text_and_its_digest(api) -> None:
    client, alpha, _log = api
    body = _get(client, "/api/v1/projects/alpha/metrics/orders/source").json()
    assert body["text"].startswith("# a comment the source route keeps\n")
    assert body["digest"] == queries.metric_source(alpha, "orders")["digest"]
    assert body["data"]["name"] == "orders" and body["parse_error"] is None


def test_report_is_the_self_contained_html_report(api) -> None:
    client, _alpha, _log = api
    resp = _get(client, "/api/v1/projects/alpha/metrics/orders/report?window=all")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert "<html" in resp.text.lower()


# ── errors ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("path", "status", "fragment"),
    [
        ("/api/v1/projects/gamma", 404, "unknown project 'gamma'"),
        ("/api/v1/projects/alpha/metrics/nope", 404, "nope"),
        ("/api/v1/projects/alpha/metrics/nope/source", 404, "unknown metric: nope"),
        ("/api/v1/projects/alpha/whatever", 404, "no such endpoint"),
        ("/api/v1", 404, "no such endpoint"),
        ("/api/v1/projects/alpha/status?windw=7d", 400, "unknown query parameter 'windw'"),
        ("/api/v1/projects/alpha/status?limit=ten", 400, "limit must be an integer"),
        ("/api/v1/projects/alpha/metrics/orders/detections?anomalies_only=maybe", 400, "true or false"),
        ("/api/v1/projects/alpha/status?window=1y", 400, "Unknown window"),
        ("/api/v1/projects/alpha/metrics/orders/datapoints?from=yesterday", 400, "ISO-8601"),
        ("/api/v1/projects?x=1", 400, "accepts: none"),
        ("/api/v1/projects/beta/status", 400, "dtk run"),
        ("/api/v1/projects/alpha/jobs", 404, "--enable-writes"),
    ],
)
def test_errors_are_json_with_the_control_layer_status(api, path, status, fragment) -> None:
    client, _alpha, _log = api
    resp = _get(client, path)
    assert resp.status_code == status, resp.text
    assert fragment in resp.json()["error"]


def test_an_encoded_slash_stays_inside_one_path_segment(api) -> None:
    client, _alpha, _log = api
    resp = _get(client, "/api/v1/projects/alpha/metrics/a%2Fb/source")
    assert resp.status_code == 404
    assert resp.json()["error"] == "unknown metric: a/b"


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_the_api_is_read_only(api, method: str) -> None:
    client, _alpha, _log = api
    resp = client.request(method, "/api/v1/projects/alpha/metrics/orders", headers=AUTH)
    assert resp.status_code == 405 and resp.headers["allow"] == "GET"
    assert "read-only" in resp.json()["error"]


def test_a_slow_query_answers_504_instead_of_hanging(tmp_path: Path, monkeypatch) -> None:
    def slow(_handle):
        time.sleep(1.5)
        return {}

    monkeypatch.setattr(queries, "get_server_info", slow)
    handle = _handle(tmp_path, "alpha", None)
    settings = ServeSettings(projects=(tmp_path,), token=TOKEN, tool_timeout=0.2)
    with TestClient(build_app(ProjectRegistry([handle]), settings)) as client:
        resp = _get(client, "/api/v1/projects/alpha")
    assert resp.status_code == 504 and "within 0.2s" in resp.json()["error"]


def test_an_unexpected_failure_is_a_logged_500(tmp_path: Path, monkeypatch) -> None:
    def boom(_handle):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(queries, "get_server_info", boom)
    handle = _handle(tmp_path, "alpha", None)
    settings = ServeSettings(projects=(tmp_path,), token=TOKEN)
    log: list[str] = []
    with TestClient(build_app(ProjectRegistry([handle]), settings, log=log.append)) as client:
        resp = _get(client, "/api/v1/projects/alpha")
    assert resp.status_code == 500 and resp.json()["error"] == "internal error: RuntimeError"
    assert any("500 /api/v1/projects/alpha: RuntimeError: disk on fire" in line for line in log)


def test_the_mcp_endpoint_is_unchanged_beside_the_api(api) -> None:
    client, _alpha, _log = api
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": "x", "method": "tools/list", "params": {}},
        headers={**AUTH, "Accept": "application/json, text/event-stream"},
    )
    assert resp.status_code == 200 and resp.json()["id"] == "x"


# ── jobs (with --enable-writes) ─────────────────────────────────────────────


def test_jobs_are_readable_once_writes_are_on(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DTK_SERVE_EDITORS", EDITOR)
    script = "import sys; print('job ran')"
    monkeypatch.setattr(
        control_commands, "pipeline_argv", lambda **kw: [sys.executable, "-c", script]
    )
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    handle = _handle(tmp_path, "alpha", internal)
    settings = ServeSettings(
        projects=(tmp_path,), token=TOKEN, identity_header=HEADER, enable_writes=True
    )
    with TestClient(build_app(ProjectRegistry([handle]), settings)) as client:
        started = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "tools/call",
                "params": {"name": "run_pipeline", "arguments": {"select": "orders"}},
            },
            headers={**AUTH, HEADER: EDITOR, "Accept": "application/json, text/event-stream"},
        ).json()["result"]["structuredContent"]
        job_id = started["job_id"]
        for _ in range(100):
            job = _get(client, f"/api/v1/projects/alpha/jobs/{job_id}?tail=10").json()
            if job["status"] != "running":
                break
            time.sleep(0.05)
        assert job["status"] == "done" and any("job ran" in line for line in job["log_tail"])
        listed = _get(client, "/api/v1/projects/alpha/jobs?limit=5").json()
        assert listed["project"] == "alpha" and listed["jobs"][0]["job_id"] == job_id
        missing = _get(client, "/api/v1/projects/alpha/jobs/nope")
        assert missing.status_code == 404 and "unknown job" in missing.json()["error"]

"""``/api/v1`` writes (RFC 0001 phase 4c·1): the MCP write tools as ``POST`` routes.

Through the real ASGI app over an in-memory DuckDB state database, with the
spawned ``dtk`` commands replaced by a ``python -c`` one-liner. Pinned here: roles
and two-step tokens behave exactly as over MCP, every call is audited with
``via=api``, the CSRF guard holds, bodies are strict, and a server without
``--enable-writes`` stays read-only.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from starlette.testclient import TestClient  # noqa: E402

import detectkit.control.commands as control_commands  # noqa: E402
from detectkit.control.registry import ProjectRegistry  # noqa: E402
from detectkit.database.duckdb_manager import DuckDBDatabaseManager  # noqa: E402
from detectkit.database.internal_tables import InternalTablesManager  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402
from tests.unit.test_serve_api import AUTH, HEADER, TOKEN, _handle, _seed  # noqa: E402

EDITOR, OPERATOR, ADMIN, READER = "ed@x.io", "op@x.io", "ad@x.io", "rd@x.io"
BASE = "/api/v1/projects/alpha"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DTK_SERVE_EDITORS", EDITOR)
    monkeypatch.setenv("DTK_SERVE_OPERATORS", OPERATOR)
    monkeypatch.setenv("DTK_SERVE_ADMINS", ADMIN)
    monkeypatch.setattr(
        control_commands,
        "pipeline_argv",
        lambda **kw: [sys.executable, "-c", "print('job ran')"],
    )
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    _seed(internal, "orders")
    handle = _handle(tmp_path, "alpha", internal)
    settings = ServeSettings(
        projects=(tmp_path,),
        token=TOKEN,
        identity_header=HEADER,
        enable_writes=True,
        config_writes="local",
    )
    with TestClient(build_app(ProjectRegistry([handle]), settings)) as c:
        yield c, internal, tmp_path


def _post(c: TestClient, path: str, body: Any, who: str | None = EDITOR, **headers: str):
    h = {**AUTH, **headers}
    if who:
        h[HEADER] = who
    return c.post(f"{BASE}{path}", json=body, headers=h)


def _wait(c: TestClient, job_id: str) -> dict[str, Any]:
    job: dict[str, Any] = {}
    for _ in range(100):
        job = c.get(f"{BASE}/jobs/{job_id}", headers=AUTH).json()
        if job["status"] != "running":
            break
        time.sleep(0.05)
    return job


def test_a_run_starts_a_job_as_the_identified_editor_and_is_audited(client) -> None:
    c, _internal, _root = client
    res = _post(c, "/jobs/run", {"select": "orders"})
    assert res.status_code == 200, res.text
    job = _wait(c, res.json()["job_id"])
    assert job["status"] == "done"
    # A run that alerts needs the operator role, over the API as over MCP.
    denied = _post(c, "/jobs/run", {"select": "orders", "steps": ["load", "alert"]})
    assert denied.status_code == 403 and "operator" in denied.json()["error"]
    anon = _post(c, "/jobs/run", {"select": "orders"}, who=None)
    assert anon.status_code == 403 and "no identity" in anon.json()["error"]
    audit = c.get(f"{BASE}/audit?limit=10", headers={**AUTH, HEADER: OPERATOR}).json()
    rows = [(r["action"], r["actor"], r["via"], r["result"]) for r in audit["records"]]
    assert ("run_pipeline", EDITOR, "api", "ok") in rows
    assert ("run_pipeline", EDITOR, "api", "denied") in rows
    assert ("run_pipeline", None, "api", "denied") in rows


def test_the_audit_log_is_for_operators(client) -> None:
    c, _internal, _root = client
    res = c.get(f"{BASE}/audit", headers={**AUTH, HEADER: EDITOR})
    assert res.status_code == 403 and "operator" in res.json()["error"]


def test_unlock_takes_two_steps_bound_to_the_person(client) -> None:
    c, internal, _root = client
    internal.acquire_lock("orders", "pipeline", "pipeline", timeout_seconds=600)
    preview = _post(c, "/unlock/preview", {"select": "orders"}, who=OPERATOR)
    assert preview.status_code == 200, preview.text
    token = preview.json()["confirmation"]
    stolen = _post(c, "/unlock", {"select": "orders", "confirmation": token}, who=ADMIN)
    assert stolen.status_code == 400
    done = _post(c, "/unlock", {"select": "orders", "confirmation": token}, who=OPERATOR)
    assert done.status_code == 200, done.text
    assert _wait(c, done.json()["job_id"])["status"] == "done"


def test_a_change_proposal_needs_the_current_digest(client) -> None:
    c, _internal, root = client
    src = c.get(f"{BASE}/metrics/orders/config-source", headers={**AUTH, HEADER: EDITOR})
    assert src.status_code == 200, src.text
    text, digest = src.json()["text"], src.json()["digest"]
    new = text.replace("threshold: 3.0", "threshold: 4.0")
    stale = _post(c, "/metrics/orders/proposals", {"yaml": new, "base_digest": "0" * 16})
    assert stale.status_code == 400 and "changed" in stale.json()["error"], stale.text
    ok = _post(c, "/metrics/orders/proposals", {"yaml": new, "base_digest": digest})
    assert ok.status_code == 200, ok.text
    assert "threshold: 4.0" in (root / "metrics" / "orders.yml").read_text()


@pytest.mark.parametrize(
    ("body", "headers", "status", "fragment"),
    [
        ({"select": "orders", "bogus": 1}, {}, 400, "unknown field 'bogus'"),
        ({}, {}, 400, "'select' is required"),
        ({"select": 5}, {}, 400, "must be a string"),
        ({"select": "orders", "steps": "load"}, {}, 400, "list of strings"),
        ({"select": "orders"}, {"Origin": "https://evil.example"}, 403, "cross-origin"),
    ],
)
def test_bodies_are_strict_and_cross_origin_posts_are_refused(
    client, body, headers, status, fragment
) -> None:
    c, _internal, _root = client
    res = _post(c, "/jobs/run", body, **headers)
    assert res.status_code == status and fragment in res.json()["error"]


def test_a_form_post_and_a_query_string_are_refused(client) -> None:
    c, _internal, _root = client
    form = c.post(f"{BASE}/jobs/run", data={"select": "orders"}, headers={**AUTH, HEADER: EDITOR})
    assert form.status_code == 400 and "application/json" in form.json()["error"]
    query = c.post(
        f"{BASE}/jobs/run?select=orders",
        json={"select": "orders"},
        headers={**AUTH, HEADER: EDITOR},
    )
    assert query.status_code == 400 and "query string" in query.json()["error"]
    same_origin = _post(c, "/jobs/run", {"select": "orders"}, Origin="http://testserver")
    assert same_origin.status_code == 200
    assert c.post(f"{BASE}/nope", json={}, headers=AUTH).status_code == 404


def test_without_writes_the_api_stays_read_only(tmp_path: Path) -> None:
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    handle = _handle(tmp_path, "alpha", internal)
    settings = ServeSettings(projects=(tmp_path,), token=TOKEN, identity_header=HEADER)
    with TestClient(build_app(ProjectRegistry([handle]), settings)) as c:
        res = c.post(f"{BASE}/jobs/run", json={"select": "orders"}, headers=AUTH)
        assert res.status_code == 405 and "--enable-writes" in res.json()["error"]
        assert c.get(f"{BASE}/audit", headers=AUTH).status_code == 404


def test_the_page_learns_the_viewers_role(client) -> None:
    """4c·2: the boot payload names the role, so the page shows only what it may do."""
    c, _internal, _root = client
    page = c.get("/ui/alpha", headers={**AUTH, HEADER: ADMIN}).text
    assert '"role": "admin"' in page or '"role":"admin"' in page
    editor = c.get("/ui/alpha", headers={**AUTH, HEADER: EDITOR}).text
    assert '"role": "editor"' in editor or '"role":"editor"' in editor
    assert '"config_writes": "local"' in editor or '"config_writes":"local"' in editor
    anon = c.get("/ui/alpha", headers=AUTH).text
    assert '"role": null' in anon or '"role":null' in anon

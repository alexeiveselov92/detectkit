"""The platform page's config side (RFC 0001 phase 4c·2b), server half.

Pinned here: the editor's draft helpers (``…/drafts/parse``, ``…/drafts/osi-inspect``)
answer editors only and write no audit row; a bad draft is a 400 with the reason;
``…/jobs/{id}/stop`` lets a job's starter stop it as an editor and anyone else only as
an operator, refuses a job another replica runs, and is audited; the boot payload
carries the Builder's channel and profile names (never a channel's config) only for a
server that takes config changes; ``stop_job`` is also an MCP write tool.
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from starlette.testclient import TestClient  # noqa: E402

import detectkit.control.commands as control_commands  # noqa: E402
from detectkit.config.profile import ProfileConfig, ProfilesConfig  # noqa: E402
from detectkit.control.actor import Actor  # noqa: E402
from detectkit.control.errors import ConflictError  # noqa: E402
from detectkit.control.registry import ProjectRegistry  # noqa: E402
from detectkit.control.roles import Role  # noqa: E402
from detectkit.database.duckdb_manager import DuckDBDatabaseManager  # noqa: E402
from detectkit.database.internal_tables import InternalTablesManager  # noqa: E402
from detectkit.serve import write_tools as w  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402
from tests.unit.test_serve_api import AUTH, HEADER, TOKEN, _handle, _seed  # noqa: E402
from tests.unit.test_serve_api_writes import (  # noqa: E402
    ADMIN,
    BASE,
    EDITOR,
    OPERATOR,
    READER,
    _post,
    _wait,
)

OTHER_EDITOR = "ed2@x.io"
SECRET = "https://hooks.example.com/super-secret-token"


def _app(tmp_path: Path, monkeypatch, *, config_writes: str | None):
    monkeypatch.setenv("DTK_SERVE_EDITORS", f"{EDITOR},{OTHER_EDITOR}")
    monkeypatch.setenv("DTK_SERVE_OPERATORS", OPERATOR)
    monkeypatch.setenv("DTK_SERVE_ADMINS", ADMIN)
    monkeypatch.setenv("DTK_SERVE_READERS", READER)
    monkeypatch.setattr(
        control_commands,
        "pipeline_argv",
        lambda **kw: [sys.executable, "-c", "import time; time.sleep(30)"],
    )
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    _seed(internal, "orders")
    handle = dataclasses.replace(
        _handle(tmp_path, "alpha", internal),
        profiles_config=ProfilesConfig(
            profiles={"prod": ProfileConfig(type="clickhouse", port=9000)},
            default_profile="prod",
            alert_channels={"oncall": {"type": "webhook", "webhook_url": SECRET}},
        ),
    )
    settings = ServeSettings(
        projects=(tmp_path,),
        token=TOKEN,
        identity_header=HEADER,
        enable_writes=True,
        config_writes=config_writes,
    )
    return TestClient(build_app(ProjectRegistry([handle]), settings))


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    with _app(tmp_path, monkeypatch, config_writes="local") as c:
        yield c


def _audit(c: TestClient) -> list[tuple[Any, ...]]:
    rows = c.get(f"{BASE}/audit?limit=50", headers={**AUTH, HEADER: OPERATOR}).json()["records"]
    return [(r["action"], r["actor"], r["result"]) for r in rows]


def test_the_draft_helpers_are_for_editors_and_change_nothing(client) -> None:
    text = (
        "name: drafted\n"
        "interval: 10min\n"
        "query: SELECT now() AS timestamp, 1 AS value\n"
        "detectors:\n  - type: mad\n"
    )
    res = _post(client, "/drafts/parse", {"text": text})
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "drafted" and res.json()["data"]["interval"] == "10min"
    bad = _post(client, "/drafts/parse", {"text": text.replace("type: mad", "type: nosuch")})
    assert bad.status_code == 400 and "detector type" in bad.json()["error"].lower()
    assert _post(client, "/drafts/parse", {"text": text}, who=READER).status_code == 403
    assert _post(client, "/drafts/parse", {"text": text}, who=None).status_code == 403
    osi = _post(client, "/drafts/osi-inspect", {"text": "semantic_model: []\n"})
    assert osi.status_code in (200, 400)  # a helper answers; it never 500s
    assert not [a for a in _audit(client) if a[0].startswith("draft")]


def test_a_job_is_stopped_by_its_starter_or_an_operator(client) -> None:
    started = _post(client, "/jobs/run", {"select": "orders"})
    assert started.status_code == 200, started.text
    job_id = started.json()["job_id"]
    other = _post(client, f"/jobs/{job_id}/stop", {}, who=OTHER_EDITOR)
    assert other.status_code == 403 and "operator" in other.json()["error"]
    mine = _post(client, f"/jobs/{job_id}/stop", {})
    assert mine.status_code == 200, mine.text
    assert mine.json()["status"] == "stopping"
    assert _wait(client, job_id)["status"] in ("stopped", "failed")
    again = _post(client, f"/jobs/{job_id}/stop", {})
    assert again.status_code == 400 and "not running" in again.json()["error"]
    # An operator may stop anyone's job.
    second = _post(client, "/jobs/run", {"select": "orders"}).json()["job_id"]
    assert _post(client, f"/jobs/{second}/stop", {}, who=OPERATOR).status_code == 200
    _wait(client, second)
    assert _post(client, "/jobs/no-such-job/stop", {}).status_code == 404
    rows = _audit(client)
    assert ("stop_job", EDITOR, "ok") in rows and ("stop_job", OTHER_EDITOR, "denied") in rows


def test_a_job_another_replica_runs_is_refused_here() -> None:
    audited: list[str] = []
    rt = SimpleNamespace(
        handle=SimpleNamespace(name="alpha"),
        jobs=SimpleNamespace(get=lambda _id: None),  # this replica holds no process
    )
    platform = SimpleNamespace(
        runtime=lambda _p: rt,
        job_view=lambda _rt, _id, _tail: {"status": "running", "actor": EDITOR},
        roles=SimpleNamespace(require=lambda actor, role, action: None),
        audit=lambda *a, **kw: audited.append(kw["result"]),
    )
    with pytest.raises(ConflictError, match="another replica"):
        w.stop_job(platform, Actor(identity=EDITOR, via="api"), project="alpha", job_id="j1")
    assert audited == ["error"]


def test_the_starter_needs_only_editor_and_others_operator() -> None:
    needed: list[Role] = []
    rt = SimpleNamespace(handle=SimpleNamespace(name="alpha"), jobs=SimpleNamespace(get=lambda _i: None))
    platform = SimpleNamespace(
        runtime=lambda _p: rt,
        job_view=lambda _rt, _id, _tail: {"status": "done", "actor": EDITOR},
        roles=SimpleNamespace(require=lambda actor, role, action: needed.append(role)),
        audit=lambda *a, **kw: None,
    )
    for who in (EDITOR, OTHER_EDITOR):
        with pytest.raises(Exception):  # noqa: B017 - the job is done either way
            w.stop_job(platform, Actor(identity=who, via="api"), project="alpha", job_id="j")
    assert needed == [Role.editor, Role.operator]


def test_the_page_gets_the_builders_names_but_no_channel_config(
    tmp_path: Path, monkeypatch
) -> None:
    with _app(tmp_path / "a", monkeypatch, config_writes="local") as c:
        page = c.get("/ui/alpha", headers={**AUTH, HEADER: EDITOR}).text
    assert '"form_meta"' in page and '"oncall"' in page and '"webhook"' in page
    assert SECRET not in page and "super-secret" not in page
    with _app(tmp_path / "b", monkeypatch, config_writes=None) as c:
        page = c.get("/ui/alpha", headers={**AUTH, HEADER: EDITOR}).text
    assert '"form_meta"' not in page  # no config changes here: no editor to seed


def test_stop_job_is_an_mcp_write_tool(client) -> None:
    listed = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={**AUTH, HEADER: OPERATOR, "Accept": "application/json, text/event-stream"},
    )
    names = {t["name"] for t in listed.json()["result"]["tools"]}
    assert "stop_job" in names

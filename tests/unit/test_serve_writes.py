"""Tests for ``dtk serve --enable-writes`` (RFC 0001 phase 3a).

Roles and confirmation tokens are tested as plain units. The write tools run
end to end through the ASGI app (Starlette ``TestClient``, raw JSON-RPC) over a
real in-memory DuckDB state database, with the spawned ``dtk`` commands
monkeypatched to trivial ``python -c`` one-liners — so jobs, their persistence
to ``_dtk_jobs`` and the ``_dtk_audit_log`` rows are real, and no pipeline runs.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from starlette.testclient import TestClient  # noqa: E402

import detectkit.control.commands as control_commands  # noqa: E402
from detectkit.cli.commands.run import select_metrics  # noqa: E402
from detectkit.config.project_config import ProjectConfig  # noqa: E402
from detectkit.control.actor import Actor  # noqa: E402
from detectkit.control.confirm import Confirmer  # noqa: E402
from detectkit.control.errors import ForbiddenError, InvalidRequestError  # noqa: E402
from detectkit.control.project import ProjectHandle  # noqa: E402
from detectkit.control.registry import ProjectRegistry  # noqa: E402
from detectkit.control.roles import Role, RoleBook  # noqa: E402
from detectkit.database.duckdb_manager import DuckDBDatabaseManager  # noqa: E402
from detectkit.database.internal_tables import InternalTablesManager  # noqa: E402
from detectkit.database.tables import INTERNAL_TABLES, PLATFORM_TABLES  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.errors import ServeError  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402

TOKEN = "s3cret"
HEADER = "X-User-Email"
EDITOR, OPERATOR, ADMIN, READER = (
    "ed@example.com",
    "op@example.com",
    "ad@example.com",
    "rd@example.com",
)
READ_VERBS = re.compile(r"^(list|get|query|replay|search|validate)_")


# ── roles ───────────────────────────────────────────────────────────────────


def test_roles_are_cumulative_case_insensitive_and_need_an_identity() -> None:
    book = RoleBook.from_env(
        {
            "DTK_SERVE_EDITORS": "Ed@Example.com, both@example.com",
            "DTK_SERVE_OPERATORS": "op@example.com",
            "DTK_SERVE_ADMINS": "both@example.com",
        }
    )
    assert book.role_of(Actor("ed@example.com", "mcp")) is Role.editor
    assert book.role_of(Actor("BOTH@example.com", "mcp")) is Role.admin
    assert book.role_of(Actor("someone@example.com", "mcp")) is Role.reader
    assert book.role_of(Actor(None, "mcp")) is None
    assert book.require(Actor("op@example.com", "mcp"), Role.editor, "x") is Role.operator
    with pytest.raises(ForbiddenError, match="needs the operator role; ed@example.com is editor"):
        book.require(Actor("ed@example.com", "mcp"), Role.operator, "x")
    with pytest.raises(ForbiddenError, match="no identity"):
        book.require(Actor(None, "mcp"), Role.editor, "x")
    assert book.counts() == {"editors": 2, "operators": 1, "admins": 1}


# ── confirmation tokens ─────────────────────────────────────────────────────


def test_confirmation_tokens_bind_action_target_person_and_expiry() -> None:
    c = Confirmer.from_secret("k", ttl_seconds=60)
    token, expires = c.issue(action="unlock", project="p", target="m", actor="a@x", now=1000)
    assert expires == 1060
    c.check(token, action="unlock", project="p", target="m", actor="a@x", now=1030)
    for kwargs, msg in [
        ({"target": "other"}, "different unlock"),
        ({"actor": "b@x"}, "different unlock"),
        ({"project": "q"}, "different unlock"),
    ]:
        args = {"action": "unlock", "project": "p", "target": "m", "actor": "a@x", "now": 1030}
        args.update(kwargs)
        with pytest.raises(InvalidRequestError, match=msg):
            c.check(token, **args)
    with pytest.raises(InvalidRequestError, match="expired"):
        c.check(token, action="unlock", project="p", target="m", actor="a@x", now=2000)
    with pytest.raises(InvalidRequestError, match="invalid confirmation"):
        c.check(token[:-2] + "xx", action="unlock", project="p", target="m", actor="a@x", now=1030)
    with pytest.raises(InvalidRequestError, match="needs a confirmation"):
        c.check(None, action="unlock", project="p", target="m", actor="a@x")
    other_key = Confirmer.from_secret("other")
    with pytest.raises(InvalidRequestError, match="invalid confirmation"):
        other_key.check(token, action="unlock", project="p", target="m", actor="a@x", now=1030)


# ── settings ────────────────────────────────────────────────────────────────


def test_writes_need_an_identity_header_and_a_served_state(tmp_path: Path) -> None:
    with pytest.raises(ServeError, match="--identity-header"):
        ServeSettings(projects=(tmp_path,), token=TOKEN, enable_writes=True)
    with pytest.raises(ServeError, match="local DuckDB"):
        ServeSettings(
            projects=(tmp_path,),
            token=TOKEN,
            enable_writes=True,
            identity_header=HEADER,
            allow_local_state=True,
        )


def test_the_pipeline_never_creates_the_platform_tables() -> None:
    assert not set(PLATFORM_TABLES) & set(INTERNAL_TABLES)


# ── end to end ──────────────────────────────────────────────────────────────


@pytest.fixture()
def platform_client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DTK_SERVE_EDITORS", EDITOR)
    monkeypatch.setenv("DTK_SERVE_OPERATORS", OPERATOR)
    monkeypatch.setenv("DTK_SERVE_ADMINS", ADMIN)
    script = "import sys; print('job ran:', ' '.join(sys.argv[1:]))"
    for name in ("pipeline_argv", "unlock_argv", "clean_argv"):
        monkeypatch.setattr(
            control_commands,
            name,
            lambda name=name, **kw: [sys.executable, "-c", script, name, kw.get("select", "")],
        )

    (tmp_path / "metrics").mkdir()
    (tmp_path / "detectkit_project.yml").write_text("name: proj\n", encoding="utf-8")
    for metric in ("orders", "signups"):
        (tmp_path / "metrics" / f"{metric}.yml").write_text(
            f'name: {metric}\ninterval: 1h\nquery: "SELECT 1"\n', encoding="utf-8"
        )
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    selected = select_metrics("orders", tmp_path)  # the scope: orders only
    handle = ProjectHandle(
        project_root=tmp_path,
        project_config=ProjectConfig(name="proj", default_profile="p"),
        profiles_config=None,
        internal=internal,
        profile_name=None,
        selector="orders",
        metrics_by_name={c.name: (p, c) for p, c in selected},
        tables_ready=True,
    )
    settings = ServeSettings(
        projects=(tmp_path,), token=TOKEN, identity_header=HEADER, enable_writes=True
    )
    log: list[str] = []
    app = build_app(ProjectRegistry([handle]), settings, log=log.append)
    with TestClient(app) as client:
        yield client, internal, log


def _call(client, tool: str, args: dict | None = None, who: str | None = None) -> dict:
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if who:
        headers[HEADER] = who
    body = {
        "jsonrpc": "2.0",
        "id": "1",
        "method": "tools/call",
        "params": {"name": tool, "arguments": args or {}},
    }
    resp = client.post("/mcp", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["result"]


def _ok(result: dict) -> dict:
    assert result["isError"] is False, result["content"][0]["text"]
    return result["structuredContent"]


def _err(result: dict) -> str:
    assert result["isError"] is True
    return result["content"][0]["text"]


def _wait_done(client, job_id: str, who: str = READER) -> dict:
    for _ in range(100):
        job = _ok(_call(client, "get_job", {"job_id": job_id}, who))
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job never finished")


def test_write_tools_are_listed_and_named_apart_from_reads(platform_client) -> None:
    client, _internal, _log = platform_client
    resp = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/json, text/event-stream",
        },
    )
    tools = {t["name"]: t for t in resp.json()["result"]["tools"]}
    writes = {"run_pipeline", "preview_unlock", "unlock", "preview_clean", "clean"}
    assert writes <= set(tools) and {"get_job", "list_jobs"} <= set(tools)
    for name, tool in tools.items():
        is_read = tool["annotations"]["readOnlyHint"] is True
        assert bool(READ_VERBS.match(name)) == is_read, name
    assert tools["clean"]["annotations"]["destructiveHint"] is True
    assert client.get("/health").json()["writes"] is True


def test_run_pipeline_roles_job_lifecycle_and_audit(platform_client) -> None:
    client, internal, _log = platform_client

    assert "no identity" in _err(_call(client, "run_pipeline", {"select": "orders"}))
    assert "needs the editor role" in _err(
        _call(client, "run_pipeline", {"select": "orders"}, READER)
    )

    started = _ok(_call(client, "run_pipeline", {"select": "orders"}, EDITOR))
    job = _wait_done(client, started["job_id"])
    assert job["status"] == "done" and job["exit_code"] == 0
    assert any("job ran: pipeline_argv orders" in line for line in job["log_tail"])

    # an alerting run pages people: operators only
    assert "needs the operator role" in _err(
        _call(client, "run_pipeline", {"select": "orders", "steps": ["alert"]}, EDITOR)
    )
    _wait_done(
        client,
        _ok(_call(client, "run_pipeline", {"select": "orders", "steps": ["alert"]}, OPERATOR))[
            "job_id"
        ],
    )

    # outside the server's scope
    assert "outside this server's scope" in _err(
        _call(client, "run_pipeline", {"select": "signups"}, ADMIN)
    )

    # the job is persisted, and listed newest first
    jobs = _ok(_call(client, "list_jobs", {}, READER))["jobs"]
    assert [j["job_id"] for j in jobs][-1] == started["job_id"]
    stored = internal.get_job_record(started["job_id"])
    assert stored is not None and stored["status"] == "done" and stored["actor"] == EDITOR

    audit = internal.list_audit_records(50)
    results = [(r["action"], r["actor"], r["result"]) for r in reversed(audit)]
    assert results[:3] == [
        ("run_pipeline", None, "denied"),
        ("run_pipeline", READER, "denied"),
        ("run_pipeline", EDITOR, "ok"),
    ]
    assert ("run_pipeline", ADMIN, "error") in results
    ok_row = next(r for r in audit if r["actor"] == EDITOR and r["result"] == "ok")
    assert ok_row["job_id"] == started["job_id"] and ok_row["via"] == "mcp"


def test_unlock_takes_two_steps_bound_to_the_person(platform_client) -> None:
    client, internal, _log = platform_client
    assert "needs the operator role" in _err(
        _call(client, "preview_unlock", {"select": "orders"}, EDITOR)
    )
    internal.acquire_lock("orders", "pipeline", "pipeline", timeout_seconds=3600)
    preview = _ok(_call(client, "preview_unlock", {"select": "orders"}, OPERATOR))
    assert preview["matched_metrics"] == 1
    assert [row["metric"] for row in preview["locked"]] == ["orders"]
    token = preview["confirmation"]

    assert "needs a confirmation" in _err(
        _call(client, "unlock", {"select": "orders", "confirmation": ""}, OPERATOR)
    )
    assert "different unlock" in _err(
        _call(client, "unlock", {"select": "orders", "confirmation": token}, ADMIN)
    )
    done = _wait_done(
        client,
        _ok(_call(client, "unlock", {"select": "orders", "confirmation": token}, OPERATOR))[
            "job_id"
        ],
    )
    assert any("unlock_argv orders" in line for line in done["log_tail"])


def test_clean_needs_admin_and_its_own_preview(platform_client) -> None:
    client, _internal, _log = platform_client
    assert "needs the admin role" in _err(
        _call(client, "preview_clean", {"metric": "orders"}, OPERATOR)
    )
    preview = _ok(_call(client, "preview_clean", {"metric": "orders"}, ADMIN))
    assert preview["name"] == "orders" and "stale_detectors" in preview
    unlock_token = _ok(_call(client, "preview_unlock", {"select": "orders"}, ADMIN))["confirmation"]
    assert "different clean" in _err(
        _call(client, "clean", {"metric": "orders", "confirmation": unlock_token}, ADMIN)
    )
    started = _ok(
        _call(client, "clean", {"metric": "orders", "confirmation": preview["confirmation"]}, ADMIN)
    )
    assert _wait_done(client, started["job_id"])["status"] == "done"

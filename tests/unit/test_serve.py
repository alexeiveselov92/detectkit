"""Tests for ``dtk serve`` (RFC 0001 phase 2): settings, project opening, the app.

The app is driven in-process through Starlette's ``TestClient`` with raw JSON-RPC
over Streamable HTTP (stateless + JSON responses, so one POST per call), the way a
gateway talks to it. Projects are DuckDB projects with no state file yet: they
open in the degraded "no data yet" shape, which is enough to exercise routing,
auth, identity and error paths; the read tools' data behavior is covered by
``test_mcp_server.py`` through the same control-layer queries.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from starlette.testclient import TestClient  # noqa: E402

from detectkit.control.errors import InvalidRequestError, NotFoundError  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.errors import ServeError  # noqa: E402
from detectkit.serve.projects import open_projects  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402

TOKEN = "s3cret-token"
READ_VERBS = re.compile(r"^(list|get|query|replay|search|validate)_")


def _write_project(root: Path, name: str, *, state_path: str = "./state.duckdb") -> Path:
    (root / "metrics").mkdir(parents=True)
    (root / "detectkit_project.yml").write_text(
        f"name: {name}\nversion: '1.0'\ndefault_profile: p\n", encoding="utf-8"
    )
    (root / "profiles.yml").write_text(
        "default_profile: p\nprofiles:\n  p:\n    type: duckdb\n"
        f"    path: {state_path}\n    internal_schema: detectkit\n    data_schema: main\n",
        encoding="utf-8",
    )
    (root / "metrics" / "orders.yml").write_text(
        'name: orders\ninterval: 1h\nquery: "SELECT 1"\n', encoding="utf-8"
    )
    return root


def _settings(*projects: Path, **kw) -> ServeSettings:
    base = {"token": TOKEN, "allow_local_state": True, "identity_header": "X-User-Email"}
    base.update(kw)
    return ServeSettings(projects=tuple(projects), **base)


@pytest.fixture()
def two_projects(tmp_path: Path) -> tuple[Path, Path]:
    return (
        _write_project(tmp_path / "a", "alpha"),
        _write_project(tmp_path / "b", "beta"),
    )


def _client(settings: ServeSettings, log: list[str] | None = None) -> TestClient:
    registry = open_projects(settings)
    sink = log.append if log is not None else (lambda _line: None)
    return TestClient(build_app(registry, settings, log=sink))


def _rpc(client: TestClient, method: str, params: dict | None = None, *, rid="r-1", **headers):
    hdrs = {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    hdrs.update(headers)
    body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers=hdrs)


def _call(client: TestClient, tool: str, args: dict | None = None, **headers):
    resp = _rpc(client, "tools/call", {"name": tool, "arguments": args or {}}, **headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ── settings ────────────────────────────────────────────────────────────────


def test_settings_require_a_token_unless_insecure_on_loopback(tmp_path: Path) -> None:
    with pytest.raises(ServeError, match="DTK_SERVE_MCP_TOKEN"):
        ServeSettings(projects=(tmp_path,))
    with pytest.raises(ServeError, match="loopback"):
        ServeSettings(projects=(tmp_path,), host="0.0.0.0", insecure_no_auth=True)
    with pytest.raises(ServeError, match="no project"):
        ServeSettings(projects=(), token=TOKEN)
    ok = ServeSettings(projects=(tmp_path,), insecure_no_auth=True)
    assert ok.token is None
    assert "s3cret" not in repr(ServeSettings(projects=(tmp_path,), token="s3cret"))


# ── opening projects ────────────────────────────────────────────────────────


def test_local_duckdb_state_is_refused_without_the_trial_flag(tmp_path: Path) -> None:
    root = _write_project(tmp_path / "a", "alpha")
    with pytest.raises(ServeError, match="local DuckDB file"):
        open_projects(_settings(root, allow_local_state=False))
    registry = open_projects(_settings(root))
    assert registry.names == ["alpha"]


def test_motherduck_state_is_not_treated_as_a_local_file(tmp_path: Path) -> None:
    from detectkit.serve import projects as projects_mod

    root = _write_project(tmp_path / "a", "alpha", state_path='"md:prod"')
    projects_mod._refuse_local_duckdb(root, None)  # must not raise


def test_bad_paths_and_duplicate_names_fail_start_up(tmp_path: Path) -> None:
    with pytest.raises(ServeError, match="not a detectkit project"):
        open_projects(_settings(tmp_path / "missing"))
    a = _write_project(tmp_path / "a", "same")
    b = _write_project(tmp_path / "b", "same")
    with pytest.raises(ServeError, match="share the name"):
        open_projects(_settings(a, b))


def test_registry_resolves_the_only_project_or_demands_one(two_projects) -> None:
    a, b = two_projects
    single = open_projects(_settings(a))
    assert single.get(None).name == "alpha"
    both = open_projects(_settings(a, b))
    with pytest.raises(InvalidRequestError, match="pass `project`"):
        both.get(None)
    with pytest.raises(NotFoundError, match="unknown project"):
        both.get("gamma")
    assert both.get("beta").name == "beta"
    listing = both.list_projects()
    assert listing["default_project"] is None
    assert [p["name"] for p in listing["projects"]] == ["alpha", "beta"]


# ── the app ─────────────────────────────────────────────────────────────────


def test_health_needs_no_auth_and_names_the_projects(two_projects) -> None:
    with _client(_settings(*two_projects)) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["projects"] == ["alpha", "beta"]


def test_mcp_requires_the_bearer(two_projects) -> None:
    with _client(_settings(*two_projects)) as client:
        assert _rpc(client, "tools/list", Authorization="").status_code == 401
        wrong = _rpc(client, "tools/list", Authorization="Bearer nope")
        assert wrong.status_code == 401
        assert wrong.headers["www-authenticate"].startswith("Bearer")
        assert _rpc(client, "tools/list").status_code == 200


def test_tool_surface_is_read_only_and_named_by_read_verbs(two_projects) -> None:
    with _client(_settings(*two_projects)) as client:
        tools = _rpc(client, "tools/list").json()["result"]["tools"]
    names = sorted(t["name"] for t in tools)
    knowledge = {"list_guides", "get_guide", "search_guides", "validate_metric"}
    assert len(names) == 20 and "list_projects" in names and knowledge <= set(names)
    assert all(READ_VERBS.match(n) for n in names)
    assert all(t["annotations"]["readOnlyHint"] is True for t in tools)
    for tool in tools:
        if tool["name"] not in knowledge | {"list_projects"}:
            assert "project" in tool["inputSchema"]["properties"]
            assert "project" not in tool["inputSchema"].get("required", [])
        assert "ctx" not in tool["inputSchema"]["properties"]


def test_string_ids_are_echoed_and_identity_is_logged(two_projects) -> None:
    log: list[str] = []
    with _client(_settings(*two_projects), log) as client:
        resp = _rpc(
            client,
            "tools/call",
            {"name": "list_projects", "arguments": {}},
            rid="gw-42",
            **{"X-User-Email": "alice@example.com"},
        )
        assert resp.json()["id"] == "gw-42"
        out = resp.json()["result"]["structuredContent"]
        assert out["count"] == 2
        _call(client, "get_metric", {"name": "orders", "project": "beta"})
    assert "  [serve] list_projects actor=alice@example.com" in log
    assert "  [serve] get_metric project=beta actor=anonymous" in log


def test_project_argument_routing_and_errors(two_projects) -> None:
    with _client(_settings(*two_projects)) as client:
        ok = _call(client, "get_metric", {"name": "orders", "project": "alpha"})["result"]
        assert ok["isError"] is False
        assert ok["structuredContent"]["name"] == "orders"

        missing = _call(client, "get_metric", {"name": "orders"})["result"]
        assert missing["isError"] is True and "pass `project`" in missing["content"][0]["text"]

        no_data = _call(client, "query_datapoints", {"metric": "orders", "project": "alpha"})
        assert no_data["result"]["isError"] is True
        assert "No data yet" in no_data["result"]["content"][0]["text"]


def test_a_single_project_needs_no_project_argument(tmp_path: Path) -> None:
    root = _write_project(tmp_path / "a", "alpha")
    with _client(_settings(root)) as client:
        result = _call(client, "get_server_info")["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["project_name"] == "alpha"
    assert result["structuredContent"]["read_only"] is True


def test_a_slow_tool_returns_an_error_instead_of_hanging(two_projects, monkeypatch) -> None:
    import time

    from detectkit.mcp import tools as mcp_tools

    def slow(_handle):
        time.sleep(1.5)
        return {}

    monkeypatch.setattr(mcp_tools, "get_server_info", slow)
    with _client(_settings(*two_projects, tool_timeout=0.2)) as client:
        result = _call(client, "get_server_info", {"project": "alpha"})["result"]
    assert result["isError"] is True
    assert "did not finish within 0.2s" in result["content"][0]["text"]


def test_insecure_mode_skips_the_bearer(tmp_path: Path) -> None:
    root = _write_project(tmp_path / "a", "alpha")
    with _client(_settings(root, token=None, insecure_no_auth=True)) as client:
        assert _rpc(client, "tools/list", Authorization="").status_code == 200


# ── isolation ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "module", ["detectkit.orchestration", "detectkit.loaders", "detectkit.cli.main"]
)
def test_the_pipeline_and_cli_never_import_serve(module: str) -> None:
    code = (
        "import importlib, sys; "
        f"importlib.import_module({module!r}); "
        "leaked = [m for m in sys.modules if m == 'detectkit.serve' "
        "or m.startswith('detectkit.serve.') or m == 'uvicorn']; "
        "print(leaked); sys.exit(1 if leaked else 0)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_serve_modules_import_without_the_sdk() -> None:
    code = (
        "import sys; "
        "sys.modules['mcp'] = None; sys.modules['mcp.server'] = None; "
        "sys.modules['mcp.server.fastmcp'] = None; sys.modules['uvicorn'] = None; "
        "import detectkit.serve.app, detectkit.serve.server; "
        "from detectkit.serve.mcp_app import fastmcp_class; "
        "from detectkit.serve.errors import ServeDependencyMissing\n"
        "try:\n    fastmcp_class()\nexcept ServeDependencyMissing as e:\n"
        "    assert 'detectkit[serve]' in str(e)\nelse:\n    raise SystemExit(2)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_project_opened_before_its_state_heals_without_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Started before the first `dtk run`: "no data yet", then data — same process."""
    from detectkit.config.profile import ProfilesConfig
    from detectkit.control.project import ProjectHandle
    from detectkit.database.internal_tables import InternalTablesManager

    monkeypatch.setattr(ProjectHandle, "PROBE_INTERVAL_SECONDS", 0.0)
    state = tmp_path / "a" / "state.duckdb"
    root = _write_project(tmp_path / "a", "alpha", state_path=str(state))
    with _client(_settings(root)) as client:
        assert client.get("/health").json()["tables_ready"] == {"alpha": False}
        cold = _call(client, "query_datapoints", {"metric": "orders"})["result"]
        assert cold["isError"] is True and "no restart is needed" in cold["content"][0]["text"]

        profile = ProfilesConfig.from_yaml(root / "profiles.yml").get_profile(None)
        writer = profile.create_manager()
        InternalTablesManager(writer).ensure_tables()  # what the first `dtk run` does
        writer.close()

        info = _call(client, "get_server_info")["result"]["structuredContent"]
        assert info["tables_ready"] is True
        warm = _call(client, "query_datapoints", {"metric": "orders"})["result"]
        assert warm["isError"] is False
        assert client.get("/health").json()["tables_ready"] == {"alpha": True}

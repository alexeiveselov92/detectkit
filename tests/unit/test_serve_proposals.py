"""Tests for config proposals (RFC 0001 phase 3b).

- ``control.proposals`` planning over a real project directory (``local`` mode);
- ``serve.forge.GitHubStore`` against an in-memory fake of the GitHub REST API
  (``httpx.MockTransport``): branch → commit → pull request, conflicts, cleanup;
- the MCP tools end to end through the ASGI app, in both modes.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
httpx = pytest.importorskip("httpx")

from starlette.testclient import TestClient  # noqa: E402

from detectkit.cli.commands.run import select_metrics  # noqa: E402
from detectkit.config.project_config import ProjectConfig  # noqa: E402
from detectkit.control import proposals  # noqa: E402
from detectkit.control.actor import Actor  # noqa: E402
from detectkit.control.errors import (  # noqa: E402
    ConflictError,
    InvalidRequestError,
    NotFoundError,
)
from detectkit.control.jobs import JobManager  # noqa: E402
from detectkit.control.metric_files import text_digest  # noqa: E402
from detectkit.control.project import ProjectHandle  # noqa: E402
from detectkit.control.registry import ProjectRegistry  # noqa: E402
from detectkit.database.duckdb_manager import DuckDBDatabaseManager  # noqa: E402
from detectkit.database.internal_tables import InternalTablesManager  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.errors import ServeError  # noqa: E402
from detectkit.serve.forge import ForgeError, GitHubStore  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402

ALICE = Actor("alice@example.com", "mcp")


def _metric(name: str, threshold: float = 3.0) -> str:
    return (
        f'name: {name}\ninterval: 1h\nquery: "SELECT 1"\n'
        f"detectors:\n  - type: mad\n    params:\n      threshold: {threshold}\n"
    )


def _project(root: Path, names=("orders",), *, internal=None) -> ProjectHandle:
    (root / "metrics").mkdir(parents=True, exist_ok=True)
    (root / "detectkit_project.yml").write_text("name: proj\n", encoding="utf-8")
    for name in names:
        (root / "metrics" / f"{name}.yml").write_text(_metric(name), encoding="utf-8")
    selected = select_metrics("*", root)
    return ProjectHandle(
        project_root=root,
        project_config=ProjectConfig(name="proj", default_profile="p"),
        profiles_config=None,
        internal=internal,
        profile_name=None,
        selector="*",
        metrics_by_name={c.name: (p, c) for p, c in selected},
        tables_ready=internal is not None,
    )


# ── planning (local store) ──────────────────────────────────────────────────


def test_plan_update_needs_a_fresh_digest_and_a_real_change(tmp_path: Path) -> None:
    project = _project(tmp_path)
    store = proposals.LocalStore(lambda _p: JobManager())
    src = proposals.get_metric_source(project, store, "orders")
    assert src["path"] == "metrics/orders.yml" and src["source"] == "project directory"

    with pytest.raises(InvalidRequestError, match="base_digest"):
        proposals.plan_update(project, store, "orders", _metric("orders", 4.0), None)
    with pytest.raises(ConflictError, match="changed in the project directory"):
        proposals.plan_update(project, store, "orders", _metric("orders", 4.0), "0" * 64)
    with pytest.raises(InvalidRequestError, match="identical"):
        proposals.plan_update(project, store, "orders", src["text"], src["digest"])
    with pytest.raises(InvalidRequestError, match="invalid metric config|invalid YAML"):
        proposals.plan_update(project, store, "orders", "name: [", src["digest"])
    with pytest.raises(InvalidRequestError, match="detector #1"):
        proposals.plan_update(project, store, "orders", _metric("orders", -1.0), src["digest"])

    change = proposals.plan_update(project, store, "orders", _metric("orders", 4.0), src["digest"])
    assert change.kind == "update" and change.summary == "update metric orders"
    result = store.submit(project, change, ALICE)
    assert result["mode"] == "local" and result["archived"]
    assert "threshold: 4.0" in (tmp_path / "metrics" / "orders.yml").read_text()


def test_plan_rename_and_create_refuse_used_names(tmp_path: Path) -> None:
    project = _project(tmp_path, ("orders", "signups"))
    store = proposals.LocalStore(lambda _p: JobManager())
    digest = proposals.get_metric_source(project, store, "orders")["digest"]
    with pytest.raises(InvalidRequestError, match="already used"):
        proposals.plan_update(project, store, "orders", _metric("signups"), digest)
    with pytest.raises(InvalidRequestError, match="already used"):
        proposals.plan_create(project, store, _metric("signups"))
    with pytest.raises(InvalidRequestError, match="can't be used in a file path"):
        proposals.plan_create(project, store, _metric("fresh"), folder="../x")
    change = proposals.plan_create(project, store, _metric("fresh"), folder="team")
    assert change.path == "metrics/team/fresh.yml"
    store.submit(project, change, ALICE)
    assert (tmp_path / "metrics" / "team" / "fresh.yml").exists()
    assert "fresh" in project.metric_names


def test_plan_delete_and_unknown_metric(tmp_path: Path) -> None:
    project = _project(tmp_path)
    store = proposals.LocalStore(lambda _p: JobManager())
    with pytest.raises(NotFoundError):
        proposals.plan_delete(project, store, "nope")
    store.submit(project, proposals.plan_delete(project, store, "orders"), ALICE)
    assert not (tmp_path / "metrics" / "orders.yml").exists()


# ── the GitHub store against a fake GitHub ──────────────────────────────────


class FakeGitHub:
    """Just enough of the GitHub REST API: one repo, branches of files, PRs."""

    def __init__(self, files: dict[str, str], *, token: str = "ghp_bot") -> None:
        self.token = token
        self.branches: dict[str, dict[str, str]] = {"main": dict(files)}
        self.commits: list[dict] = []
        self.pulls: list[dict] = []
        self.fail_pulls = False
        self.deleted_refs: list[str] = []

    def _sha(self, text: str) -> str:
        return text_digest(text)[:40]

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"message": "Bad credentials"})
        path = request.url.path
        m = re.match(r"^/repos/acme/config(?P<rest>.*)$", path)
        if not m:
            return httpx.Response(404, json={"message": "Not Found"})
        rest, method = m.group("rest"), request.method
        body = json.loads(request.content) if request.content else {}
        if rest == "" and method == "GET":
            return httpx.Response(200, json={"default_branch": "main"})
        if rest.startswith("/contents/"):
            fpath = rest[len("/contents/") :]
            if method == "GET":
                files = self.branches.get(request.url.params.get("ref", "main"), {})
                if fpath not in files:
                    return httpx.Response(404, json={"message": "Not Found"})
                text = files[fpath]
                return httpx.Response(
                    200,
                    json={
                        "type": "file",
                        "sha": self._sha(text),
                        "content": base64.b64encode(text.encode()).decode(),
                    },
                )
            files = self.branches[body["branch"]]
            if fpath in files and body.get("sha") != self._sha(files[fpath]):
                return httpx.Response(409, json={"message": "sha mismatch"})
            self.commits.append({"method": method, "path": fpath, **body})
            if method == "PUT":
                files[fpath] = base64.b64decode(body["content"]).decode()
                return httpx.Response(201, json={})
            files.pop(fpath)
            return httpx.Response(200, json={})
        if rest.startswith("/git/ref/heads/") and method == "GET":
            return httpx.Response(200, json={"object": {"sha": "abc123"}})
        if rest == "/git/refs" and method == "POST":
            name = body["ref"].removeprefix("refs/heads/")
            self.branches[name] = dict(self.branches["main"])
            return httpx.Response(201, json={})
        if rest.startswith("/git/refs/heads/") and method == "DELETE":
            self.deleted_refs.append(rest[len("/git/refs/heads/") :])
            return httpx.Response(204)
        if rest == "/pulls" and method == "POST":
            if self.fail_pulls:
                return httpx.Response(422, json={"message": "Validation Failed"})
            number = len(self.pulls) + 1
            pr = {
                "number": number,
                "html_url": f"https://github.com/acme/config/pull/{number}",
                "title": body["title"],
                "body": body["body"],
                "head": {"ref": body["head"]},
                "base": body["base"],
                "created_at": "2026-11-28T00:00:00Z",
            }
            self.pulls.append(pr)
            return httpx.Response(201, json=pr)
        if rest == "/pulls" and method == "GET":
            return httpx.Response(200, json=self.pulls)
        return httpx.Response(404, json={"message": f"unhandled {method} {rest}"})


def _store(fake: FakeGitHub, **kw) -> GitHubStore:
    client = httpx.Client(transport=httpx.MockTransport(fake.handler))
    return GitHubStore(repo="acme/config", token="ghp_bot", client=client, **kw)


def test_github_change_opens_a_pr_from_a_bot_naming_the_actor(tmp_path: Path) -> None:
    project = _project(tmp_path)
    fake = FakeGitHub({"monitoring/metrics/orders.yml": _metric("orders")})
    store = _store(fake, default_path="monitoring")
    src = proposals.get_metric_source(project, store, "orders")
    assert src["source"] == "default branch"

    change = proposals.plan_update(project, store, "orders", _metric("orders", 5.0), src["digest"])
    result = store.submit(project, change, ALICE)

    assert result["mode"] == "pr" and result["applied"] is False
    assert result["pull_request"] == "https://github.com/acme/config/pull/1"
    assert result["branch"].startswith("dtk/update-orders-")
    assert fake.branches["main"]["monitoring/metrics/orders.yml"] == _metric("orders")  # untouched
    assert "threshold: 5.0" in fake.branches[result["branch"]]["monitoring/metrics/orders.yml"]
    commit = fake.commits[-1]
    assert "Requested-by: alice@example.com (via mcp)" in commit["message"]
    pr = fake.pulls[-1]
    assert pr["base"] == "main" and "alice@example.com" in pr["body"]
    assert "Nothing is live until this pull request is merged" in pr["body"]
    assert store.list_proposals(project, "orders")[0]["number"] == 1
    assert store.list_proposals(project, "signups") == []


def test_github_create_delete_conflict_and_cleanup(tmp_path: Path) -> None:
    project = _project(tmp_path)
    fake = FakeGitHub({"metrics/orders.yml": _metric("orders")})
    store = _store(fake)

    created = store.submit(project, proposals.plan_create(project, store, _metric("fresh")), ALICE)
    assert fake.branches[created["branch"]]["metrics/fresh.yml"] == _metric("fresh")

    deleted = store.submit(project, proposals.plan_delete(project, store, "orders"), ALICE)
    assert "metrics/orders.yml" not in fake.branches[deleted["branch"]]

    digest = proposals.get_metric_source(project, store, "orders")["digest"]
    change = proposals.plan_update(project, store, "orders", _metric("orders", 6.0), digest)
    fake.branches["main"]["metrics/orders.yml"] = _metric("orders", 7.0)  # someone merged
    with pytest.raises(ConflictError, match="changed on main"):
        store.submit(project, change, ALICE)

    fake.fail_pulls = True
    digest = proposals.get_metric_source(project, store, "orders")["digest"]
    change = proposals.plan_update(project, store, "orders", _metric("orders", 8.0), digest)
    with pytest.raises(ForgeError, match="422"):
        store.submit(project, change, ALICE)
    assert fake.deleted_refs and fake.deleted_refs[-1].startswith("dtk/update-orders-")


def test_github_bad_token_is_a_clear_error(tmp_path: Path) -> None:
    fake = FakeGitHub({}, token="other")
    with pytest.raises(ForgeError, match="DTK_SERVE_GIT_TOKEN"):
        _store(fake).base_branch()


def test_settings_for_config_writes(tmp_path: Path) -> None:
    base = {"projects": (tmp_path,), "token": "t", "identity_header": "X-User"}
    with pytest.raises(ServeError, match="needs --enable-writes"):
        ServeSettings(**base, config_writes="local")
    with pytest.raises(ServeError, match="--git-repo"):
        ServeSettings(**base, enable_writes=True, config_writes="pr")
    with pytest.raises(ServeError, match="DTK_SERVE_GIT_TOKEN"):
        ServeSettings(**base, enable_writes=True, config_writes="pr", git_repo="acme/config")
    s = ServeSettings(
        **base,
        enable_writes=True,
        config_writes="pr",
        git_repo="acme/config",
        git_token="ghp_secret_value",
        git_paths=("mon", "beta=other/dir/"),
    )
    assert s.parsed_git_paths() == ("mon", {"beta": "other/dir"})
    assert "ghp_secret_value" not in repr(s)


# ── end to end through the MCP endpoint ─────────────────────────────────────


def _call(client, tool: str, args: dict, who: str | None) -> dict:
    headers = {
        "Authorization": "Bearer tok",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if who:
        headers["X-User-Email"] = who
    resp = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": "1",
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        },
        headers=headers,
    )
    return resp.json()["result"]


@pytest.fixture()
def endpoint(tmp_path: Path, monkeypatch):
    def make(mode: str, fake: FakeGitHub | None = None):
        monkeypatch.setenv("DTK_SERVE_EDITORS", "ed@example.com")
        monkeypatch.setenv("DTK_SERVE_ADMINS", "ad@example.com")
        if fake is not None:
            real_client = httpx.Client
            monkeypatch.setattr(
                httpx,
                "Client",
                lambda **kw: real_client(transport=httpx.MockTransport(fake.handler)),
            )
        internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
        internal.ensure_tables()
        handle = _project(tmp_path, internal=internal)
        settings = ServeSettings(
            projects=(tmp_path,),
            token="tok",
            identity_header="X-User-Email",
            enable_writes=True,
            config_writes=mode,
            git_repo="acme/config" if mode == "pr" else None,
            git_token="ghp_bot" if mode == "pr" else None,
        )
        return (
            TestClient(build_app(ProjectRegistry([handle]), settings, log=lambda _l: None)),
            internal,
        )

    return make


def test_pr_mode_end_to_end(endpoint, tmp_path: Path) -> None:
    fake = FakeGitHub({"metrics/orders.yml": _metric("orders")})
    client, internal = endpoint("pr", fake)
    with client:
        src = _call(client, "get_metric_source", {"metric": "orders"}, None)["structuredContent"]
        reader = _call(
            client,
            "propose_metric_change",
            {"metric": "orders", "yaml": _metric("orders", 4.5), "base_digest": src["digest"]},
            "someone@example.com",
        )
        assert reader["isError"] and "needs the editor role" in reader["content"][0]["text"]
        ok = _call(
            client,
            "propose_metric_change",
            {"metric": "orders", "yaml": _metric("orders", 4.5), "base_digest": src["digest"]},
            "ed@example.com",
        )
        assert ok["isError"] is False, ok["content"][0]["text"]
        url = ok["structuredContent"]["pull_request"]
        listed = _call(client, "list_proposals", {}, None)["structuredContent"]
        assert listed["count"] == 1 and listed["proposals"][0]["url"] == url

        preview = _call(client, "preview_delete_metric", {"metric": "orders"}, "ad@example.com")
        token = preview["structuredContent"]["confirmation"]
        gone = _call(
            client,
            "propose_metric_delete",
            {"metric": "orders", "confirmation": token},
            "ad@example.com",
        )
        assert gone["isError"] is False
        rows = internal.list_audit_records(50)  # before shutdown closes the connection
    # the served project directory is never written in pr mode
    assert (tmp_path / "metrics" / "orders.yml").read_text() == _metric("orders")
    audit = {(r["action"], r["result"]) for r in rows}
    assert ("propose_metric_change", "denied") in audit
    assert ("propose_metric_change", "ok") in audit
    ok_row = next(r for r in rows if r["action"] == "propose_metric_change" and r["result"] == "ok")
    assert ok_row["detail"] == url


def test_local_mode_writes_in_place(endpoint, tmp_path: Path) -> None:
    client, _internal = endpoint("local")
    with client:
        src = _call(client, "get_metric_source", {"metric": "orders"}, None)["structuredContent"]
        ok = _call(
            client,
            "propose_metric_change",
            {"metric": "orders", "yaml": _metric("orders", 4.5), "base_digest": src["digest"]},
            "ed@example.com",
        )
        assert ok["isError"] is False and ok["structuredContent"]["applied"] is True
        listed = _call(client, "list_proposals", {}, None)["structuredContent"]
        assert listed["mode"] == "local" and listed["count"] == 0
    assert "threshold: 4.5" in (tmp_path / "metrics" / "orders.yml").read_text()
    assert list((tmp_path / "metrics" / ".history").rglob("*.yml"))

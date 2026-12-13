"""Unit tests for the control layer (``detectkit.control``).

The doors (``dtk ui``'s HTTP routes, ``dtk mcp``'s tools) are covered end to end
by ``test_ui_server.py`` / ``test_mcp_server.py``; these pin the layer's own
contract: typed errors, the actor on every action, the ``on_action`` audit seam,
project handles, and the isolation from the pipeline.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import detectkit.control.commands as control_commands
from detectkit.config.project_config import ProjectConfig
from detectkit.control import actions, queries
from detectkit.control.actions import ActionEvent
from detectkit.control.actor import Actor
from detectkit.control.errors import (
    ConflictError,
    ControlError,
    InvalidRequestError,
    NotFoundError,
    NotReadyError,
)
from detectkit.control.jobs import JobManager
from detectkit.control.project import ProjectHandle, load_project
from detectkit.mcp import tools
from detectkit.mcp.errors import McpProjectError

ACTOR = Actor(identity="alice@example.com", via="web")


def _metric_text(name: str) -> str:
    return f'name: {name}\ninterval: 1h\nquery: "SELECT 1"\n'


def _project(tmp_path: Path, names: list[str], *, events: list[ActionEvent] | None = None):
    from detectkit.config.metric_config import MetricConfig

    metrics_dir = tmp_path / "metrics"
    metrics_dir.mkdir(parents=True, exist_ok=True)
    by_name = {}
    for name in names:
        path = metrics_dir / f"{name}.yml"
        path.write_text(_metric_text(name), encoding="utf-8")
        by_name[name] = (path, MetricConfig.from_yaml_file(path))
    return ProjectHandle(
        project_root=tmp_path,
        project_config=ProjectConfig(name="proj", default_profile="p"),
        profiles_config=None,
        internal=None,
        profile_name="prod",
        selector="*",
        metrics_by_name=by_name,
        tables_ready=False,
        on_action=events.append if events is not None else None,
    )


# ── actor / errors ──────────────────────────────────────────────────────────


def test_actor_display_names_the_person_or_local() -> None:
    assert ACTOR.display == "alice@example.com via web"
    assert Actor.local("mcp").display == "local via mcp"
    assert Actor.local("web").identity is None


def test_error_statuses_keep_dtk_ui_responses_unchanged() -> None:
    assert NotFoundError("x").http_status == 404
    for cls in (InvalidRequestError, ConflictError, NotReadyError, ControlError):
        assert cls("x").http_status == 400


# ── project handle ──────────────────────────────────────────────────────────


def test_handle_lookup_scope_and_not_ready(tmp_path: Path) -> None:
    project = _project(tmp_path, ["orders", "signups"])
    assert project.name == "proj"
    assert [c.name for _p, c in project.metrics] == ["orders", "signups"]
    assert project.find_metric("nope") is None
    with pytest.raises(NotFoundError, match="not in this server's selected scope"):
        project.require_metric("nope")
    with pytest.raises(NotReadyError, match="dtk run"):
        project.require_internal()


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_not_ready_handle_probes_again_after_the_interval(tmp_path, monkeypatch) -> None:
    probes: list[object] = []
    answers = iter([False, True])

    def probe(internal: object) -> tuple[bool, None]:
        probes.append(internal)
        return next(answers), None

    monkeypatch.setattr("detectkit.control.project.probe_tables", probe)
    project = _project(tmp_path, ["orders"])
    clock = _Clock()
    project.internal, project.clock = object(), clock  # type: ignore[assignment]

    with pytest.raises(NotReadyError, match="no restart is needed"):
        project.require_internal()  # probe 1: still missing
    with pytest.raises(NotReadyError):
        project.require_internal()  # inside the interval: no probe
    assert len(probes) == 1

    clock.now += ProjectHandle.PROBE_INTERVAL_SECONDS
    assert project.require_internal() is project.internal  # probe 2: there now
    assert project.tables_ready is True
    clock.now += 3600
    project.require_internal()
    assert len(probes) == 2  # ready stays ready: no more probes


def test_a_handle_without_a_manager_reopens_it(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("detectkit.control.project.probe_tables", lambda _internal: (True, None))
    manager = object()
    attempts: list[int] = []

    def reopen() -> object:
        attempts.append(1)
        if len(attempts) == 1:
            raise FileNotFoundError("state file does not exist")
        return manager

    project = _project(tmp_path, ["orders"])
    clock = _Clock()
    project.reopen, project.clock = reopen, clock  # type: ignore[assignment]
    assert project.refresh_ready() is False
    with pytest.raises(NotReadyError, match="not reachable"):
        project.require_internal()
    clock.now += ProjectHandle.PROBE_INTERVAL_SECONDS
    assert project.require_internal() is manager
    assert len(attempts) == 2


def test_a_probe_that_raises_names_the_database_error(tmp_path, monkeypatch) -> None:
    """A refused setting or login reads as itself, not as "no data yet, run dtk run"."""

    class _Manager:
        internal_location = "tech"

        def table_exists(self, _table: str, schema: str | None = None) -> bool:
            raise RuntimeError(
                "Code: 164.\nDB::Exception: Cannot modify 'max_execution_time' setting "
                "in readonly mode. (READONLY)\nStack trace:\n0. DB::Exception::Exception"
            )

    class _Internal:
        _manager = _Manager()

    project = _project(tmp_path, ["orders"])
    project.internal = _Internal()  # type: ignore[assignment]
    with pytest.raises(NotReadyError) as info:
        project.require_internal()
    message = str(info.value)
    assert message.startswith(
        "Can't read the state database: Code: 164. DB::Exception: Cannot modify "
        "'max_execution_time' setting in readonly mode. (READONLY). The server"
    )
    assert "Stack trace" not in message
    assert "dtk run" not in message and "no restart is needed" in message
    assert project.probe_error is not None and project.tables_ready is False


def test_a_reopen_failure_other_than_a_missing_file_is_named(tmp_path) -> None:
    def reopen() -> object:
        raise ConnectionRefusedError("[Errno 111] Connection refused")

    project = _project(tmp_path, ["orders"])
    project.reopen = reopen  # type: ignore[assignment]
    with pytest.raises(NotReadyError, match=r"Can't read the state database: \[Errno 111\]"):
        project.require_internal()


def test_server_info_reports_a_healed_handle(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("detectkit.control.project.probe_tables", lambda _internal: (True, None))
    project = _project(tmp_path, ["orders"])
    project.internal = object()  # type: ignore[assignment]
    project.profiles_config = None
    assert queries.get_server_info(project)["tables_ready"] is True


def test_replace_metrics_swaps_the_list(tmp_path: Path) -> None:
    project = _project(tmp_path, ["orders", "signups"])
    project.replace_metrics(project.metrics[1:])
    assert project.metric_names == {"signups"}


def test_load_project_without_a_project_file_is_a_control_error(tmp_path: Path) -> None:
    with pytest.raises(InvalidRequestError, match="detectkit_project.yml"):
        load_project(project_root=tmp_path, selector="*", profile=None)


# ── metric-file actions carry the actor to the audit seam ───────────────────


def test_create_update_delete_emit_events_with_the_actor(tmp_path: Path) -> None:
    events: list[ActionEvent] = []
    project = _project(tmp_path, ["orders"], events=events)
    jobs = JobManager()

    created = actions.create_metric(project, ACTOR, text=_metric_text("signups"), folder="")
    assert created["name"] == "signups"
    assert project.metric_names == {"orders", "signups"}

    updated = actions.update_metric(
        project, jobs, ACTOR, "signups", text=_metric_text("signups") + "description: d\n"
    )
    assert updated["renamed_from"] is None and updated["archived"]

    deleted = actions.delete_metric(project, jobs, ACTOR, "signups", confirm="signups")
    assert deleted["name"] == "signups"
    assert project.metric_names == {"orders"}

    assert [(e.action, e.target, e.actor, e.project) for e in events] == [
        ("metric_create", "signups", ACTOR, "proj"),
        ("metric_update", "signups", ACTOR, "proj"),
        ("metric_delete", "signups", ACTOR, "proj"),
    ]


def test_refused_actions_emit_nothing(tmp_path: Path) -> None:
    events: list[ActionEvent] = []
    project = _project(tmp_path, ["orders"], events=events)
    jobs = JobManager()
    with pytest.raises(InvalidRequestError, match="confirmation mismatch"):
        actions.delete_metric(project, jobs, ACTOR, "orders", confirm="other")
    with pytest.raises(NotFoundError, match="unknown metric"):
        actions.update_metric(project, jobs, ACTOR, "nope", text=_metric_text("nope"))
    with pytest.raises(InvalidRequestError):
        actions.create_metric(project, ACTOR, text="   ")
    assert events == []
    assert (tmp_path / "metrics" / "orders.yml").exists()


def test_metric_edit_refused_while_a_tuner_holds_it(tmp_path: Path, monkeypatch) -> None:
    project = _project(tmp_path, ["orders"])
    jobs = JobManager()
    monkeypatch.setattr(jobs, "running_tune_for", lambda m: object() if m == "orders" else None)
    with pytest.raises(ConflictError, match="tuner for orders is running"):
        actions.update_metric(project, jobs, ACTOR, "orders", text=_metric_text("orders"))
    with pytest.raises(ConflictError, match="tuner for orders is running"):
        actions.start_clean(project, jobs, ACTOR, metric="orders")


# ── job actions ─────────────────────────────────────────────────────────────


def test_start_run_validates_spawns_and_emits(tmp_path: Path, monkeypatch) -> None:
    events: list[ActionEvent] = []
    project = _project(tmp_path, ["orders"], events=events)
    jobs = JobManager()
    seen: dict = {}

    def fake_argv(**kwargs):
        seen.update(kwargs)
        return [sys.executable, "-c", "import time; time.sleep(5)"]

    monkeypatch.setattr(control_commands, "pipeline_argv", fake_argv)
    try:
        with pytest.raises(InvalidRequestError, match="'select'"):
            actions.start_run(project, jobs, ACTOR, select="")
        with pytest.raises(InvalidRequestError, match="invalid steps"):
            actions.start_run(project, jobs, ACTOR, select="orders", steps=["bogus"])
        with pytest.raises(InvalidRequestError, match="'from'"):
            actions.start_run(project, jobs, ACTOR, select="orders", from_date="yesterday")

        result = actions.start_run(project, jobs, ACTOR, select="orders", steps=["load"])
        assert seen["profile"] == "prod" and seen["steps"] == ["load"]
        assert events[-1] == ActionEvent(
            "run", "proj", ACTOR, "orders", {"job_id": result["job_id"]}
        )

        with pytest.raises(ConflictError, match="already running"):
            actions.start_unlock(project, jobs, ACTOR, select="orders")

        assert actions.stop_job(project, jobs, ACTOR, result["job_id"]) == {"ok": True}
        assert events[-1].action == "stop"
    finally:
        jobs.shutdown()


def test_job_status_unknown_job_is_not_found() -> None:
    with pytest.raises(NotFoundError, match="unknown job"):
        actions.job_status(JobManager(), "nope", 0)


# ── queries ─────────────────────────────────────────────────────────────────


def test_metric_entries_and_cockpit_reads_answer_unknown_metric(tmp_path: Path) -> None:
    project = _project(tmp_path, ["orders"])
    entries = queries.metric_entries(project)
    assert [e["name"] for e in entries] == ["orders"]
    assert entries[0]["interval_seconds"] == 3600
    with pytest.raises(NotFoundError, match="unknown metric: nope"):
        queries.metric_stats(project, "nope", "7d")
    with pytest.raises(InvalidRequestError, match="Unknown window"):
        queries.overview(project, "bogus")


def test_mcp_tools_translate_control_errors(tmp_path: Path) -> None:
    project = _project(tmp_path, ["orders"])
    with pytest.raises(McpProjectError, match="not in this server's selected scope"):
        tools.get_metric(project, "nope")
    with pytest.raises(McpProjectError, match="No data yet"):
        tools.query_datapoints(project, "orders")


# ── isolation ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("module", ["detectkit.orchestration", "detectkit.loaders"])
def test_pipeline_never_imports_the_control_layer(module: str) -> None:
    code = (
        "import importlib, sys; "
        f"importlib.import_module({module!r}); "
        "leaked = [m for m in sys.modules if m == 'detectkit.control' "
        "or m.startswith('detectkit.control.')]; "
        "print(leaked); sys.exit(1 if leaked else 0)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_metric_source_carries_the_query_file_sql_inside_the_project_only(tmp_path: Path) -> None:
    from detectkit.control.queries import _query_file_text

    (tmp_path / "sql").mkdir()
    (tmp_path / "sql" / "m.sql").write_text("SELECT 1 AS value\n")
    (tmp_path.parent / "outside.sql").write_text("SELECT secret\n")

    class _H:
        project_root = tmp_path

    h: Any = _H()
    assert _query_file_text(h, {"query_file": "sql/m.sql"}) == "SELECT 1 AS value\n"
    assert _query_file_text(h, {"query_file": "../outside.sql"}) is None
    assert _query_file_text(h, {"query_file": "sql/missing.sql"}) is None
    assert _query_file_text(h, {"query": "SELECT 2"}) is None
    assert _query_file_text(h, None) is None


def test_a_metric_file_is_replaced_whole_and_leaves_no_temp_file(tmp_path: Path) -> None:
    from detectkit.config.metric_io import write_text_atomic

    target = tmp_path / "m.yml"
    target.write_text("name: old\n")
    write_text_atomic(target, "name: new\n")
    assert target.read_text() == "name: new\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["m.yml"]

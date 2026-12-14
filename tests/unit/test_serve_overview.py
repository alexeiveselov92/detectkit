"""``dtk serve --overview-refresh``: the web overview's server-side cache (RFC 0001 4b·2).

The cache keeps every metric's status row per window, rebuilds only the rows whose
metric ran since (``_dtk_tasks`` activity) or that aged out, and hands a client the
whole table at once and then only what changed after its cursor. Tested directly
(the warm-up driven by ``refresh_once`` with a fake clock) and through the route.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from starlette.testclient import TestClient  # noqa: E402

from detectkit.control import queries  # noqa: E402
from detectkit.control.errors import InvalidRequestError  # noqa: E402
from detectkit.control.registry import ProjectRegistry  # noqa: E402
from detectkit.database.duckdb_manager import DuckDBDatabaseManager  # noqa: E402
from detectkit.database.internal_tables import InternalTablesManager  # noqa: E402
from detectkit.serve import overview_cache as oc  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402
from detectkit.serve.web import boot_payload  # noqa: E402
from tests.unit.test_serve_api import AUTH, TOKEN, _handle, _seed  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _project(tmp_path: Path) -> tuple[Any, InternalTablesManager]:
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    _seed(internal, "orders")
    return _handle(tmp_path / "a", "alpha", internal), internal


def _overview(handle: Any, clock: _Clock) -> oc.ProjectOverview:
    return oc.ProjectOverview(handle, refresh_seconds=15, log=lambda _l: None, clock=clock)


def _run(internal: InternalTablesManager, metric: str) -> None:
    """What a `dtk run` leaves behind in `_dtk_tasks`: its pipeline lock, taken and released."""
    internal.acquire_lock(metric, "pipeline", "pipeline", timeout_seconds=60)
    internal.release_lock(metric, "pipeline", "pipeline", status="completed")


def test_activity_is_the_latest_task_update_per_metric(tmp_path: Path) -> None:
    _handle_, internal = _project(tmp_path)
    assert internal.get_metric_activity() == {}
    _run(internal, "orders")
    first = internal.get_metric_activity()
    assert set(first) == {"orders"}
    _run(internal, "orders")
    assert internal.get_metric_activity()["orders"] >= first["orders"]


def test_a_cold_window_is_pending_then_complete(tmp_path: Path) -> None:
    handle, _internal = _project(tmp_path)
    ov = _overview(handle, _Clock())
    snap = ov.snapshot("7d")
    assert snap["pending"] == ["orders", "signups"] and not snap["complete"]
    assert ov.refresh_once() == 2
    snap = ov.snapshot("7d")
    assert snap["complete"] and snap["full"] and snap["cursor"] == 2
    by_name = {r["name"]: r for r in snap["rows"]}
    assert set(by_name) == {"orders", "signups"}
    # The cached row is the row /status serves.
    direct = queries.get_metric_status(handle, "orders", "7d")
    assert {k: v for k, v in by_name["orders"].items() if k != "lag_seconds"} == {
        k: v for k, v in direct.items() if k != "lag_seconds"
    }


def test_only_a_metric_that_ran_is_rebuilt_and_sent(tmp_path: Path, monkeypatch) -> None:
    handle, internal = _project(tmp_path)
    clock = _Clock()
    ov = _overview(handle, clock)
    ov.refresh_once()
    cursor = ov.snapshot("7d")["cursor"]
    built: list[str] = []
    real = queries.get_metric_status

    def counting(h: Any, name: str, window: str = "7d", **kw: Any) -> dict[str, Any]:
        built.append(name)
        return real(h, name, window, **kw)

    monkeypatch.setattr(oc.q, "get_metric_status", counting)
    assert ov.refresh_once() == 0 and built == []  # nothing ran, nothing aged
    _seed(internal, "signups")
    _run(internal, "signups")
    assert ov.refresh_once() == 1 and built == ["signups"]
    delta = ov.snapshot("7d", since=cursor)
    assert [r["name"] for r in delta["rows"]] == ["signups"] and not delta["full"]
    assert ov.snapshot("7d", since=delta["cursor"])["rows"] == []


def test_an_aged_row_is_rebuilt_but_unchanged_rows_are_not_resent(
    tmp_path: Path, monkeypatch
) -> None:
    handle, _internal = _project(tmp_path)
    clock = _Clock()
    ov = _overview(handle, clock)
    monkeypatch.setattr(
        oc.q, "get_metric_status", lambda h, name, window="7d", **_kw: {"name": name, "w": window}
    )
    ov.refresh_once()
    cursor = ov.snapshot("7d")["cursor"]
    clock.t += oc.MAX_AGE_SECONDS + 1
    assert ov.refresh_once() == 0  # rebuilt, came out identical
    assert ov.snapshot("7d", since=cursor)["rows"] == []


def test_a_failing_metric_is_that_rows_error(tmp_path: Path, monkeypatch) -> None:
    handle, _internal = _project(tmp_path)
    ov = _overview(handle, _Clock())

    def boom(h: Any, name: str, window: str = "7d", **_kw: Any) -> dict[str, Any]:
        if name == "signups":
            raise RuntimeError("connection reset")
        return {"name": name}

    monkeypatch.setattr(oc.q, "get_metric_status", boom)
    ov.refresh_once()
    snap = ov.snapshot("7d")
    assert snap["errors"] == {"signups": "connection reset"}
    assert [r["name"] for r in snap["rows"]] == ["orders"] and snap["complete"]


def test_windows_are_warmed_on_demand_and_dropped_when_idle(tmp_path: Path, monkeypatch) -> None:
    handle, _internal = _project(tmp_path)
    clock = _Clock()
    ov = _overview(handle, clock)
    monkeypatch.setattr(
        oc.q, "get_metric_status", lambda h, name, window="7d", **_kw: {"name": name}
    )
    ov.snapshot("30d")
    ov.refresh_once()
    assert ov.snapshot("30d")["complete"]
    clock.t += oc.IDLE_SECONDS + 1
    ov.refresh_once()
    assert set(ov._boards) == {oc.WARM_WINDOW}  # 30d dropped; the default stays warm
    with pytest.raises(InvalidRequestError):
        ov.snapshot("fortnight")
    with pytest.raises(InvalidRequestError):
        ov.snapshot("7d", since=-1)


def test_any_window_the_status_route_takes_is_cached_up_to_a_cap(
    tmp_path: Path, monkeypatch
) -> None:
    """A 14-day range or an absolute one is served from the cache like a preset, so a
    reload doesn't recompute every row; past MAX_WINDOWS the least wanted window goes."""
    handle, _internal = _project(tmp_path)
    clock = _Clock()
    ov = _overview(handle, clock)
    built: list[str] = []
    monkeypatch.setattr(
        oc.q,
        "get_metric_status",
        lambda h, name, window="7d", **_kw: built.append(window) or {"name": name},
    )
    for window in ("14d", "2026-12-01T00:00..2026-12-08T00:00"):
        assert ov.snapshot(window)["pending"]
        ov.refresh_once()
        assert ov.snapshot(window)["complete"]
    before = len(built)
    assert ov.snapshot("14d")["complete"]  # a reload: no row is built again
    assert len(built) == before
    for i in range(oc.MAX_WINDOWS + 2):
        clock.t += 1
        ov.snapshot(f"{i + 1}h")
    assert len(ov._boards) == oc.MAX_WINDOWS + 1  # the on-demand ones + the warm one
    assert oc.WARM_WINDOW in ov._boards and "14d" not in ov._boards


def test_the_warm_windows_idle_time_and_cap_are_settings(tmp_path: Path, monkeypatch) -> None:
    """`--overview-windows 24h,30d` keeps those warm (and not 7d); `--overview-idle` and
    `--overview-max-windows` bound the ones opened on demand."""
    handle, _internal = _project(tmp_path)
    clock = _Clock()
    monkeypatch.setattr(
        oc.q, "get_metric_status", lambda h, name, window="7d", **_kw: {"name": name}
    )
    ov = oc.ProjectOverview(
        handle,
        refresh_seconds=15,
        log=lambda _l: None,
        clock=clock,
        warm_windows=("24h", "30d"),
        idle_seconds=120,
        max_windows=2,
    )
    assert set(ov._boards) == {"24h", "30d"}
    for window in ("1h", "2h", "3h"):
        clock.t += 1
        ov.snapshot(window)
    assert set(ov._boards) == {"24h", "30d", "2h", "3h"}
    clock.t += 121
    ov.refresh_once()
    assert set(ov._boards) == {"24h", "30d"}  # the warm ones never idle out


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"overview_windows": ("fortnight",)}, "--overview-windows"),
        ({"overview_windows": ()}, "--overview-windows"),
        ({"overview_idle": 5}, "--overview-idle"),
        ({"overview_max_windows": 0}, "--overview-max-windows"),
        ({"read_cache_mb": -1}, "--read-cache-mb"),
    ],
)
def test_bad_overview_settings_are_refused(tmp_path: Path, kwargs: dict, message: str) -> None:
    from detectkit.serve.errors import ServeError

    with pytest.raises(ServeError, match=message):
        ServeSettings(projects=(tmp_path,), token=TOKEN, overview_refresh=30, **kwargs)


def test_a_cursor_from_before_a_restart_gets_the_full_table(tmp_path: Path, monkeypatch) -> None:
    handle, _internal = _project(tmp_path)
    ov = _overview(handle, _Clock())
    monkeypatch.setattr(
        oc.q, "get_metric_status", lambda h, name, window="7d", **_kw: {"name": name}
    )
    ov.refresh_once()
    snap = ov.snapshot("7d", since=999)
    assert snap["full"] and len(snap["rows"]) == 2


# ── the route and the page's boot flag ──────────────────────────────────────


def test_the_route_serves_the_cache_and_is_off_by_default(tmp_path: Path) -> None:
    handle, _internal = _project(tmp_path)
    registry = ProjectRegistry([handle])
    path = "/api/v1/projects/alpha/overview"
    off = ServeSettings(projects=(tmp_path,), token=TOKEN)
    with TestClient(build_app(registry, off)) as c:
        res = c.get(path, headers=AUTH)
        assert res.status_code == 404 and "--overview-refresh" in res.json()["error"]
    assert "overview" not in boot_payload(registry, "alpha", "7d")["platform"]

    # A fresh project: closing the first app closed the first one's state connection.
    handle, _internal = _project(tmp_path / "on")
    on = ServeSettings(projects=(tmp_path,), token=TOKEN, overview_refresh=60)
    with TestClient(build_app(ProjectRegistry([handle]), on)) as c:
        body: dict[str, Any] = {}
        for _ in range(100):  # the warm-up thread fills it within moments
            body = c.get(path, headers=AUTH).json()
            if body["complete"]:
                break
            time.sleep(0.05)
        assert body["complete"] and {r["name"] for r in body["rows"]} == {"orders", "signups"}
        delta = c.get(f"{path}?since={body['cursor']}", headers=AUTH).json()
        assert delta["rows"] == [] and not delta["full"]
        assert c.get(f"{path}?since=x", headers=AUTH).status_code == 400
        page = c.get("/ui/alpha", headers=AUTH).text
        assert '"overview": true' in page or '"overview":true' in page


def test_the_refresh_setting_is_validated(tmp_path: Path) -> None:
    from detectkit.serve.errors import ServeError

    with pytest.raises(ServeError, match="overview-refresh"):
        ServeSettings(projects=(tmp_path,), token=TOKEN, overview_refresh=0.5)


def test_the_warm_up_heals_a_cold_start_with_no_traffic(tmp_path: Path) -> None:
    """A pod nobody has asked anything yet still finds its tables on the next tick."""
    handle, _internal = _project(tmp_path)
    handle.tables_ready = False  # opened before the grant / the first `dtk run`
    clock = _Clock()
    handle.clock = clock
    ov = _overview(handle, clock)
    assert ov.refresh_once() == 2  # the tick's probe found the tables, then built
    assert handle.tables_ready is True


def test_the_pass_computes_moved_metrics_pages_ahead(tmp_path: Path, monkeypatch) -> None:
    handle, internal = _project(tmp_path)
    ov = _overview(handle, _Clock())
    charts: list[tuple[str, str]] = []
    scans: list[str] = []
    monkeypatch.setattr(
        oc.q,
        "metric_report_payload",
        lambda h, name, window, events=True: charts.append((name, window)) or {},
    )
    monkeypatch.setattr(oc.q, "list_anomaly_events", lambda h, window="7d": scans.append(window))
    _seed(internal, "signups")
    _run(internal, "signups")
    ov.refresh_once()
    assert ("signups", "3w") in charts and set(scans) == {"7d", "3w"}
    charts.clear()
    scans.clear()
    ov.refresh_once()
    assert charts == [] and scans == []  # nothing ran since: nothing recomputed
    _run(internal, "signups")
    ov.refresh_once()
    assert charts == [("signups", "3w")]


def test_the_read_cache_budget_reaches_every_project(tmp_path: Path) -> None:
    handle, _internal = _project(tmp_path)
    settings = ServeSettings(projects=(tmp_path,), token=TOKEN, read_cache_mb=64)
    build_app(ProjectRegistry([handle]), settings)
    assert handle.memo.max_bytes == 64 * 2**20

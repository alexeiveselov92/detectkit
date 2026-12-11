"""End-to-end checks against a real single-node Trino.

Runs the official ``trinodb/trino`` Docker image (coordinator + worker in one
JVM) and talks to it through the **real** ``trino`` client via a ``type: trino``
profile. Fixtures live in the built-in ``memory`` catalog, so no external
storage is needed. Covers the eager connect probe, naive ``timestamp`` and
tz-aware ``timestamp with time zone`` results, lowercase column names and the
hybrid load path into a DuckDB state file.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pytest

pytestmark = pytest.mark.integration

pytest.importorskip("trino")

from testcontainers.core.container import DockerContainer  # noqa: E402
from testcontainers.core.waiting_utils import wait_for_logs  # noqa: E402

from detectkit.config.profile import ProfileConfig  # noqa: E402
from detectkit.database.trino_manager import TrinoSourceManager  # noqa: E402

_IMAGE = "trinodb/trino:latest"


@pytest.fixture(scope="module")
def trino_endpoint() -> Iterator[tuple[str, int]]:
    container = (
        DockerContainer(_IMAGE)
        # Small heap: fits a ~7GB CI runner next to everything else.
        .with_env("JAVA_TOOL_OPTIONS", "-Xmx2G").with_exposed_ports(8080)
    )
    container.start()
    try:
        wait_for_logs(container, "SERVER STARTED", timeout=240)
        yield container.get_container_host_ip(), int(container.get_exposed_port(8080))
    finally:
        container.stop()


@pytest.fixture(scope="module")
def source_manager(trino_endpoint: tuple[str, int]) -> Iterator[TrinoSourceManager]:
    """Build the manager through the REAL profile seam (probe included)."""
    host, port = trino_endpoint
    profile = ProfileConfig.model_validate(
        {
            "type": "trino",
            "host": host,
            "port": port,
            "user": "detectkit",
            "catalog": "memory",
            "schema": "default",
        }
    )
    manager = profile.create_source_manager()
    assert isinstance(manager, TrinoSourceManager)

    manager.execute_query(
        "CREATE TABLE events (ts timestamp(3), ts_tz timestamp(3) with time zone, value double)"
    )
    manager.execute_query(
        "INSERT INTO events VALUES "
        "(TIMESTAMP '2024-01-01 00:00:00', TIMESTAMP '2024-01-01 02:00:00 +02:00', 1.0), "
        "(TIMESTAMP '2024-01-01 00:01:00', TIMESTAMP '2024-01-01 02:01:00 +02:00', 2.0), "
        "(TIMESTAMP '2024-01-01 00:02:00', TIMESTAMP '2024-01-01 02:02:00 +02:00', 3.0)"
    )
    try:
        yield manager
    finally:
        manager.close()
        manager.close()  # idempotent


def test_query_rows_naive_and_tz_aware(source_manager: TrinoSourceManager):
    rows = source_manager.execute_query(
        "SELECT ts AS timestamp, ts_tz, value AS Value FROM events ORDER BY ts"
    )
    # Bare identifiers are lowercased by Trino; an explicit alias keeps its case
    # (no Snowflake-style folding is applied or needed).
    assert [set(r) for r in rows] == [{"timestamp", "ts_tz", "Value"}] * 3
    assert [r["Value"] for r in rows] == [1.0, 2.0, 3.0]
    assert rows[0]["timestamp"] == datetime(2024, 1, 1, 0, 0)
    assert rows[0]["timestamp"].tzinfo is None
    assert rows[0]["ts_tz"].tzinfo is not None


@pytest.mark.parametrize("column", ["ts", "ts_tz"])
def test_hybrid_load_trino_source_duckdb_state(
    source_manager: TrinoSourceManager, tmp_path, column: str
):
    """The metric's SQL runs on Trino; datapoints land in DuckDB state."""
    pytest.importorskip("duckdb")
    from detectkit.config.metric_config import MetricConfig
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager
    from detectkit.orchestration.task_manager import TaskManager

    class _OneManagerProfiles:
        def create_source_manager(self, profile_name: str) -> TrinoSourceManager:
            assert profile_name == "lake"
            return source_manager

    state_manager = DuckDBDatabaseManager(path=str(tmp_path / "state.duckdb"))
    internal = InternalTablesManager(state_manager)
    internal.ensure_tables()
    try:
        config = MetricConfig(
            name=f"hybrid_trino_{column}",
            interval="1min",
            query=f"SELECT {column} AS timestamp, value FROM events ORDER BY 1",
            loading_start_time="2024-01-01 00:00:00",
            source_profile="lake",
        )
        tm = TaskManager(
            internal_manager=internal,
            db_manager=state_manager,
            profiles_config=_OneManagerProfiles(),
            project_config=None,
            state_profile_name="state",
        )
        result = tm._run_load_step(
            config,
            from_date=datetime(2024, 1, 1, 0, 0),
            to_date=datetime(2024, 1, 1, 0, 3),
            full_refresh=False,
        )
        assert result["points_loaded"] == 3
        assert internal.get_last_datapoint_timestamp(config.name) == datetime(2024, 1, 1, 0, 2)
    finally:
        state_manager.close()

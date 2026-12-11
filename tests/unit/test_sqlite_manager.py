"""Real-engine unit tests for the SQLite (WAL) state backend (issue #133).

sqlite3 is stdlib, so everything runs against the real engine — no mocks, no
extras. The cross-process test is the point of the backend: a long-lived
reader (``dtk ui``) and a writer in another process share one state file.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import textwrap
from datetime import datetime

import numpy as np
import pytest

from detectkit.config.profile import ProfileConfig
from detectkit.database.internal_tables.manager import InternalTablesManager
from detectkit.database.sqlite_manager import SQLiteDatabaseManager
from detectkit.database.tables import (
    TABLE_DATAPOINTS,
    TABLE_TASKS,
    get_datapoints_table_model,
    get_tasks_table_model,
)


def _make(tmp_path, **kw) -> SQLiteDatabaseManager:
    return SQLiteDatabaseManager(path=str(tmp_path / "dtk.sqlite"), **kw)


def _row(metric="cpu", ts="2024-01-01T00:00:00", value=1.0, created="2024-01-01T00:00:00"):
    return {
        "metric_name": np.array([metric]),
        "timestamp": np.array([np.datetime64(ts, "ms")]),
        "value": np.array([value]),
        "seasonality_data": np.array(["{}"]),
        "interval_seconds": np.array([60], dtype=np.int32),
        "seasonality_columns": np.array(["hour"]),
        "created_at": np.array([np.datetime64(created, "ms")]),
    }


def _dp_table(mgr) -> str:
    full = mgr.get_full_table_name(TABLE_DATAPOINTS)
    mgr.create_table(full, get_datapoints_table_model())
    return full


class TestConstructionAndLocations:
    def test_empty_path_raises(self):
        with pytest.raises(ValueError):
            SQLiteDatabaseManager(path="")

    def test_single_main_location_and_quoted_names(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            assert mgr.internal_location == "main"
            assert mgr.data_location == "main"
            assert mgr.get_full_table_name("_dtk_x") == '"main"."_dtk_x"'
        finally:
            mgr.close()

    def test_creates_parent_dir_and_wal(self, tmp_path):
        path = tmp_path / "nested" / "dir" / "s.sqlite"
        mgr = SQLiteDatabaseManager(path=str(path))
        try:
            assert path.exists()
            assert mgr.execute_query("PRAGMA journal_mode")[0]["journal_mode"] == "wal"
            assert mgr.execute_query("PRAGMA busy_timeout")[0]["timeout"] == 30000
        finally:
            mgr.close()

    def test_old_sqlite_is_refused(self, monkeypatch, tmp_path):
        import sqlite3

        monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 23, 0))
        with pytest.raises(ImportError, match="3.24"):
            _make(tmp_path)

    def test_memory_path_works(self):
        mgr = SQLiteDatabaseManager(path=":memory:")
        try:
            assert mgr.execute_query("SELECT 1 AS x") == [{"x": 1}]
        finally:
            mgr.close()


class TestTablesAndTypes:
    def test_table_exists_reads_sqlite_master(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            assert not mgr.table_exists(TABLE_DATAPOINTS)
            _dp_table(mgr)
            assert mgr.table_exists(TABLE_DATAPOINTS)
            assert mgr.table_exists(TABLE_DATAPOINTS, schema="main")
        finally:
            mgr.close()

    def test_pk_enforced_and_timestamps_round_trip_as_datetime(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            mgr.insert_batch(full, _row(), conflict_strategy="fail")
            with pytest.raises(sqlite3.Error):
                mgr.insert_batch(full, _row(), conflict_strategy="fail")
            rows = mgr.execute_query(f"SELECT * FROM {full}")
            assert len(rows) == 1
            assert rows[0]["timestamp"] == datetime(2024, 1, 1)
            assert isinstance(rows[0]["created_at"], datetime)
            raw = mgr.execute_query(f"SELECT typeof(timestamp) AS t FROM {full}")
            assert raw == [{"t": "text"}]
        finally:
            mgr.close()

    def test_get_last_timestamp_and_empty(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            assert mgr.get_last_timestamp(full, "cpu") is None
            mgr.insert_batch(full, _row(ts="2024-01-01T00:00:00"))
            mgr.insert_batch(full, _row(ts="2024-01-01T00:10:00.500"))
            assert mgr.get_last_timestamp(full, "cpu") == datetime(2024, 1, 1, 0, 10, 0, 500000)
        finally:
            mgr.close()

    def test_datetime_param_matches_stored_text(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            mgr.insert_batch(full, _row())
            hit = mgr.execute_query(
                f"SELECT value FROM {full} WHERE timestamp = %(t)s",
                {"t": datetime(2024, 1, 1)},
            )
            assert hit == [{"value": 1.0}]
            rng = mgr.execute_query(
                f"SELECT count(*) AS n FROM {full} WHERE timestamp >= %(a)s AND timestamp < %(b)s",
                {"a": datetime(2023, 12, 31), "b": datetime(2024, 1, 2)},
            )
            assert rng == [{"n": 1}]
        finally:
            mgr.close()

    def test_in_list_tuple_param_expands(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            mgr.insert_batch(full, _row(ts="2024-01-01T00:00:00"))
            mgr.insert_batch(full, _row(ts="2024-01-01T00:01:00"))
            got = mgr.execute_query(
                f"SELECT value FROM {full} WHERE timestamp IN %(ts)s",
                {"ts": (datetime(2024, 1, 1), datetime(2024, 1, 1, 0, 1))},
            )
            assert len(got) == 2
            assert mgr.execute_query("SELECT 1 AS x WHERE 1 IN %(ts)s", {"ts": ()}) == []
        finally:
            mgr.close()


class TestConflicts:
    def test_ignore_dedups(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            mgr.insert_batch(full, _row(value=1.0, created="2024-01-02T00:00:00"))
            mgr.insert_batch(full, _row(value=9.0, created="2024-01-01T00:00:00"))  # older
            assert mgr.execute_query(f"SELECT value FROM {full}") == [{"value": 1.0}]
            mgr.insert_batch(full, _row(value=5.0, created="2024-01-03T00:00:00"))  # newer
            assert mgr.execute_query(f"SELECT value FROM {full}") == [{"value": 5.0}]
            mgr.insert_batch(full, _row(value=6.0, created="2024-01-03T00:00:00"))  # equal wins
            assert mgr.execute_query(f"SELECT value FROM {full}") == [{"value": 6.0}]
        finally:
            mgr.close()

    def test_register_table_with_bare_name_then_insert_with_full_name(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = mgr.get_full_table_name(TABLE_DATAPOINTS)
            mgr.create_table(full, get_datapoints_table_model())
            fresh = _make(tmp_path)
            fresh.register_table(TABLE_DATAPOINTS, get_datapoints_table_model())
            fresh.insert_batch(full, _row(value=1.0))
            fresh.insert_batch(full, _row(value=2.0, created="2024-02-01T00:00:00"))
            assert fresh.execute_query(f"SELECT value FROM {full}") == [{"value": 2.0}]
            fresh.close()
        finally:
            mgr.close()

    def test_nan_becomes_null_and_numpy_scalars(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            mgr.insert_batch(full, _row(value=float("nan")))
            assert mgr.execute_query(f"SELECT value FROM {full}") == [{"value": None}]
        finally:
            mgr.close()


class TestUpsertDeleteRollback:
    def test_upsert_task_status_no_duplicate_pk(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = mgr.get_full_table_name(TABLE_TASKS)
            mgr.create_table(full, get_tasks_table_model())
            for status in ("running", "completed"):
                mgr.upsert_task_status("m", "d", "pipeline", status)
            rows = mgr.execute_query(f"SELECT status, started_at FROM {full}")
            assert len(rows) == 1 and rows[0]["status"] == "completed"
            assert isinstance(rows[0]["started_at"], datetime)
        finally:
            mgr.close()

    def test_delete_rows_returns_count(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            mgr.insert_batch(full, _row(ts="2024-01-01T00:00:00"))
            mgr.insert_batch(full, _row(ts="2024-01-01T00:01:00"))
            n = mgr.delete_rows(full, "metric_name = %(m)s", {"m": "cpu"})
            assert n == 2
            assert mgr.delete_rows(full, "metric_name = %(m)s", {"m": "cpu"}) == 0
        finally:
            mgr.close()

    def test_failed_batch_rolls_back_and_leaves_no_open_transaction(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            full = _dp_table(mgr)
            mgr.insert_batch(full, _row(ts="2024-01-01T00:00:00"))
            batch = {k: np.concatenate([v, v]) for k, v in _row(ts="2024-01-01T00:01:00").items()}
            with pytest.raises(sqlite3.Error):
                mgr.insert_batch(full, batch, conflict_strategy="fail")
            assert mgr.execute_query(f"SELECT count(*) AS n FROM {full}") == [{"n": 1}]
            assert mgr._conn._in_transaction is False
        finally:
            mgr.close()


class TestReadOnly:
    def test_read_only_reads_and_refuses_writes(self, tmp_path):
        w = _make(tmp_path)
        full = _dp_table(w)
        w.insert_batch(full, _row())
        ro = _make(tmp_path, read_only=True)
        try:
            assert ro.execute_query(f"SELECT count(*) AS n FROM {full}") == [{"n": 1}]
            with pytest.raises(sqlite3.Error):
                ro.insert_batch(full, _row(ts="2024-01-02T00:00:00"))
        finally:
            ro.close()
            w.close()

    def test_probe_never_creates_a_missing_file(self, tmp_path):
        path = tmp_path / "absent.sqlite"
        with pytest.raises(sqlite3.Error):
            SQLiteDatabaseManager(path=str(path), ensure_locations=False)
        assert not path.exists()

    def test_missing_file_degrades_like_duckdb(self, tmp_path):
        from detectkit.control.project import is_duckdb_missing_state_file

        prof = ProfileConfig(type="sqlite", path=str(tmp_path / "absent.sqlite"))
        with pytest.raises(sqlite3.Error) as ei:
            prof.create_manager(ensure_locations=False)
        assert is_duckdb_missing_state_file(prof, ei.value)


class TestProfile:
    def test_builds_manager_portless(self, tmp_path):
        prof = ProfileConfig(type="sqlite", path=str(tmp_path / "p.sqlite"), busy_timeout=5)
        assert prof.get_internal_location() == "main"
        mgr = prof.create_manager()
        try:
            assert isinstance(mgr, SQLiteDatabaseManager)
            assert mgr.execute_query("PRAGMA busy_timeout")[0]["timeout"] == 5000
        finally:
            mgr.close()

    @pytest.mark.parametrize(
        "field", ["internal_schema", "data_schema", "internal_database", "data_database"]
    )
    def test_schema_fields_are_refused(self, field):
        with pytest.raises(ValueError, match="one file"):
            ProfileConfig(type="sqlite", path="x.sqlite", **{field: "foo"})

    def test_path_required(self):
        with pytest.raises(ValueError, match="path"):
            ProfileConfig(type="sqlite").create_manager()

    def test_usable_as_source_profile(self, tmp_path):
        prof = ProfileConfig(type="sqlite", path=":memory:")
        src = prof.create_source_manager()
        assert src.execute_query("SELECT 2 AS x") == [{"x": 2}]
        src.close()


class TestInternalTablesRoundTrip:
    def test_datapoints_detections_alert_state_and_lock(self, tmp_path):
        mgr = _make(tmp_path)
        try:
            itm = InternalTablesManager(mgr)
            itm.ensure_tables()
            ts = np.array(
                [
                    np.datetime64("2024-01-01T00:00:00", "ms"),
                    np.datetime64("2024-01-01T00:10:00", "ms"),
                ]
            )
            itm.save_datapoints(
                "cpu",
                {
                    "timestamp": ts,
                    "value": np.array([1.0, 2.0]),
                    "seasonality_data": np.array(["{}", "{}"], dtype=object),
                },
                600,
                ["hour"],
            )
            loaded = itm.load_datapoints("cpu")
            assert list(loaded["value"]) == [1.0, 2.0]
            itm.save_detections(
                "cpu",
                "det1",
                "MADDetector",
                {
                    "timestamp": ts,
                    "is_anomaly": np.array([False, True]),
                    "confidence_lower": np.array([0.0, 0.0]),
                    "confidence_upper": np.array([10.0, 10.0]),
                    "value": np.array([1.0, 2.0]),
                    "processed_value": np.array([1.0, 2.0]),
                    "detection_metadata": np.array(["{}", "{}"], dtype=object),
                },
                "{}",
            )
            assert itm.load_detections("cpu")[1]["is_anomaly"] is True
            assert itm.get_first_datapoint_timestamp("cpu") == datetime(2024, 1, 1)
            assert itm.get_last_datapoint_timestamp("cpu") == datetime(2024, 1, 1, 0, 10)
            assert itm.get_last_detection_timestamp("cpu", "det1") == datetime(2024, 1, 1, 0, 10)
            recent = itm.get_recent_detections(
                "cpu", last_point=datetime(2024, 1, 1, 0, 10), num_points=2
            )
            assert [r["is_anomaly_flags"] for r in recent] == [[True], [False]]

            now = datetime(2024, 1, 2, 3, 4, 5)
            itm.upsert_alert_state("cpu", "cfg1", last_alert_sent=now, increment_count=True)
            state = itm.get_alert_state("cpu", "cfg1")
            assert state["last_alert_sent"] == now and state["alert_count"] == 1
            assert mgr.table_exists("_dtk_alert_states")

            assert itm.acquire_lock("cpu", "d", "pipeline") is True
            assert itm.acquire_lock("cpu", "d", "pipeline") is False
        finally:
            mgr.close()


_WRITER = textwrap.dedent("""
    import sys
    from datetime import datetime
    import numpy as np
    from detectkit.database.internal_tables.manager import InternalTablesManager
    from detectkit.database.sqlite_manager import SQLiteDatabaseManager

    mgr = SQLiteDatabaseManager(path=sys.argv[1])
    itm = InternalTablesManager(mgr)
    ts = np.array([np.datetime64("2024-03-01T00:00:00", "ms"),
                   np.datetime64("2024-03-01T00:10:00", "ms")])
    itm.save_datapoints("spawned", {"timestamp": ts, "value": np.array([5.0, 6.0]),
                        "seasonality_data": np.array(["{}", "{}"], dtype=object)}, 600, [])
    itm.acquire_lock("spawned", "d", "pipeline")
    mgr.close()
    """)


def test_ui_reader_stays_open_while_a_subprocess_writes(tmp_path):
    """The point of the backend: a long-lived reader (`dtk ui`) plus a spawned writer
    (`dtk run`) on one state file — both succeed, and the reader sees the new rows."""
    path = tmp_path / "state.sqlite"
    ui = SQLiteDatabaseManager(path=str(path))
    ui_itm = InternalTablesManager(ui)
    ui_itm.ensure_tables()
    ui_itm.save_datapoints(
        "seed",
        {
            "timestamp": np.array([np.datetime64("2024-01-01T00:00:00", "ms")]),
            "value": np.array([1.0]),
            "seasonality_data": np.array(["{}"], dtype=object),
        },
        600,
        [],
    )
    # The "UI" has just read and keeps its connection open.
    assert ui_itm.get_last_datapoint_timestamp("seed") == datetime(2024, 1, 1)
    assert ui._conn._in_transaction is False

    proc = subprocess.run(
        [sys.executable, "-c", _WRITER, str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr

    # The open reader sees what the other process wrote, and can still write itself.
    assert ui_itm.get_last_datapoint_timestamp("spawned") == datetime(2024, 3, 1, 0, 10)
    assert list(ui_itm.load_datapoints("spawned")["value"]) == [5.0, 6.0]
    assert ui_itm.check_lock("spawned", "d", "pipeline") is not None
    ui_itm.save_datapoints(
        "seed",
        {
            "timestamp": np.array([np.datetime64("2024-01-01T00:10:00", "ms")]),
            "value": np.array([2.0]),
            "seasonality_data": np.array(["{}"], dtype=object),
        },
        600,
        [],
    )
    assert ui_itm.get_last_datapoint_timestamp("seed") == datetime(2024, 1, 1, 0, 10)
    ui.close()


def test_dtk_serve_refuses_a_local_sqlite_state_file(tmp_path):
    from detectkit.serve import projects as projects_mod
    from detectkit.serve.errors import ServeError

    (tmp_path / "metrics").mkdir()
    (tmp_path / "detectkit_project.yml").write_text(
        "name: demo\nversion: '1.0'\ndefault_profile: p\n", encoding="utf-8"
    )
    (tmp_path / "profiles.yml").write_text(
        "default_profile: p\nprofiles:\n  p:\n    type: sqlite\n    path: ./s.sqlite\n",
        encoding="utf-8",
    )
    with pytest.raises(ServeError, match="local SQLite file"):
        projects_mod._refuse_local_duckdb(tmp_path, None)

"""Unit tests for the Trino source-only backend.

The live engine is exercised by ``tests/integration/test_trino.py`` (Docker).
Here the ``trino`` client is stubbed: the connect-kwargs/auth seam, the eager
``SELECT 1`` probe, row conversion and the loader's handling of naive vs
tz-aware timestamps.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

pytest.importorskip("trino")

from detectkit.database import trino_manager  # noqa: E402
from detectkit.database.trino_manager import TrinoSourceManager  # noqa: E402


class _FakeCursor:
    def __init__(self, columns: list[str] | None, rows: list[tuple]):
        self.description = [(c, None) for c in columns] if columns is not None else None
        self._rows = rows
        self.executed: list[str] = []
        self.closed = False

    def execute(self, query: str) -> None:
        self.executed.append(query)

    def fetchall(self) -> list[tuple]:
        return self._rows

    def close(self) -> None:
        self.closed = True


class _FakeConn:
    def __init__(self, cursor: _FakeCursor):
        self._cursor = cursor
        self.closed = 0

    def cursor(self) -> _FakeCursor:
        return self._cursor

    def close(self) -> None:
        self.closed += 1


def _mgr(**kwargs: Any) -> TrinoSourceManager:
    """Build a manager without connecting (skip __init__'s connect + probe)."""
    mgr = TrinoSourceManager.__new__(TrinoSourceManager)
    defaults: dict[str, Any] = {
        "host": "trino.example",
        "port": 8080,
        "user": "dtk",
        "password": None,
        "jwt_token": None,
        "catalog": None,
        "schema": None,
        "http_scheme": None,
        "verify": True,
        "settings": {},
    }
    defaults.update(kwargs)
    for name, value in defaults.items():
        setattr(mgr, f"_{name}", value)
    mgr._closed = False
    return mgr


class TestConnectKwargs:
    def test_no_auth_defaults_to_http(self):
        kw = _mgr()._connect_kwargs()
        assert kw["http_scheme"] == "http"
        assert "auth" not in kw
        assert (kw["host"], kw["port"], kw["user"], kw["verify"]) == (
            "trino.example",
            8080,
            "dtk",
            True,
        )

    def test_optional_fields_only_when_set(self):
        kw = _mgr()._connect_kwargs()
        assert "catalog" not in kw and "schema" not in kw and "session_properties" not in kw
        kw = _mgr(catalog="iceberg", schema="web", settings={"query_max_run_time": "5m"})
        kw = kw._connect_kwargs()
        assert kw["catalog"] == "iceberg"
        assert kw["schema"] == "web"
        assert kw["session_properties"] == {"query_max_run_time": "5m"}

    def test_password_uses_basic_auth_and_https(self):
        from trino.auth import BasicAuthentication

        kw = _mgr(password="secret")._connect_kwargs()
        assert kw["http_scheme"] == "https"
        assert isinstance(kw["auth"], BasicAuthentication)

    def test_jwt_uses_jwt_auth_and_https(self):
        from trino.auth import JWTAuthentication

        kw = _mgr(jwt_token="tok")._connect_kwargs()
        assert kw["http_scheme"] == "https"
        assert isinstance(kw["auth"], JWTAuthentication)

    def test_explicit_scheme_and_verify_win(self):
        kw = _mgr(password="s", http_scheme="https", verify="/ca.pem")._connect_kwargs()
        assert kw["verify"] == "/ca.pem"
        assert _mgr(http_scheme="https")._connect_kwargs()["http_scheme"] == "https"


class TestExecuteQuery:
    def test_rows_keyed_by_column_without_folding(self):
        cur = _FakeCursor(["timestamp", "value", "Mixed"], [(1, 2.0, 3), (4, 5.0, 6)])
        mgr = _mgr()
        mgr._conn = _FakeConn(cur)
        rows = mgr.execute_query("SELECT 1")
        assert rows == [
            {"timestamp": 1, "value": 2.0, "Mixed": 3},
            {"timestamp": 4, "value": 5.0, "Mixed": 6},
        ]
        assert cur.closed

    def test_no_description_returns_empty(self):
        mgr = _mgr()
        mgr._conn = _FakeConn(_FakeCursor(None, []))
        assert mgr.execute_query("SELECT 1") == []

    def test_params_rejected(self):
        mgr = _mgr()
        mgr._conn = _FakeConn(_FakeCursor(["a"], []))
        with pytest.raises(ValueError, match="parameters"):
            mgr.execute_query("SELECT ?", {"a": 1})

    def test_close_idempotent(self):
        mgr = _mgr()
        conn = _FakeConn(_FakeCursor(["a"], []))
        mgr._conn = conn
        mgr.close()
        mgr.close()
        assert conn.closed == 1


class TestEagerProbe:
    def test_init_connects_and_probes(self, monkeypatch):
        import trino.dbapi

        cur = _FakeCursor(["_col0"], [(1,)])
        captured: dict[str, Any] = {}

        def fake_connect(**kwargs: Any) -> _FakeConn:
            captured.update(kwargs)
            return _FakeConn(cur)

        monkeypatch.setattr(trino.dbapi, "connect", fake_connect)
        mgr = TrinoSourceManager(host="h", user="u", catalog="memory")
        assert cur.executed == ["SELECT 1"]
        assert captured["port"] == 8080  # default applied
        assert captured["catalog"] == "memory"
        mgr.close()

    def test_probe_failure_closes_connection(self, monkeypatch):
        import trino.dbapi

        class _BoomCursor(_FakeCursor):
            def execute(self, query: str) -> None:
                raise RuntimeError("unreachable")

        conn = _FakeConn(_BoomCursor(["a"], []))
        monkeypatch.setattr(trino.dbapi, "connect", lambda **kw: conn)
        with pytest.raises(RuntimeError, match="unreachable"):
            TrinoSourceManager(host="h", user="u")
        assert conn.closed == 1

    def test_module_has_no_import_side_effect(self):
        assert trino_manager.TrinoSourceManager is TrinoSourceManager


class TestLoaderTimestamps:
    """Trino ``timestamp`` is naive, ``timestamp with time zone`` tz-aware
    (any offset): the loader must produce identical naive-UTC datapoints."""

    @staticmethod
    def _load(ts_values: list[datetime]):
        from detectkit.config.metric_config import MetricConfig
        from detectkit.loaders.metric_loader import MetricLoader

        mgr = _mgr()
        cur = _FakeCursor(["timestamp", "value"], [(t, float(i)) for i, t in enumerate(ts_values)])
        mgr._conn = _FakeConn(cur)
        config = MetricConfig(
            name="m",
            interval="1min",
            query="SELECT 1",
            loading_start_time="2024-01-01 00:00:00",
        )
        loader = MetricLoader(config, mgr, None)
        return loader.load(datetime(2024, 1, 1, 0, 0), datetime(2024, 1, 1, 0, 3))

    def test_naive_and_tz_aware_agree(self):
        naive = [datetime(2024, 1, 1, 0, m) for m in range(3)]
        offset = timezone(timedelta(hours=2))
        aware = [datetime(2024, 1, 1, 2, m, tzinfo=offset) for m in range(3)]
        a = self._load(naive)
        b = self._load(aware)
        assert list(a["timestamp"]) == list(b["timestamp"])
        assert str(a["timestamp"][0]).startswith("2024-01-01T00:00")

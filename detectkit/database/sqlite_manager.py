"""SQLite database manager implementation (WAL state backend).

Implements :class:`BaseDatabaseManager` for SQLite on top of the shared
:class:`SQLDatabaseManager`. SQLite is an **in-process, single-file** database
from the standard library (``sqlite3``: no extra, no new dependency).

**Why it exists.** A DuckDB file is read-write for one process at a time, so a
long-lived ``dtk ui`` and the ``dtk run`` it spawns conflict on the same state
file. SQLite in **WAL** mode allows one writer plus many readers across
processes, so ``dtk ui`` + a spawned ``dtk run`` on one laptop file just work.
For that to hold, no transaction may stay open between manager calls (a
parked read transaction pins the WAL; a parked write transaction blocks the
other process's writes): the adapter below opens a transaction lazily on the
first write and every manager-level operation commits or rolls back before it
returns.

**Location model: one file, the ``main`` database.** SQLite has no schemas.
Every table lives in ``main``; :meth:`get_full_table_name` returns
``"main"."<table>"`` and both locations report ``"main"``. A profile that sets
``internal_schema`` / ``data_schema`` (or the database-style equivalents) is
refused at profile validation rather than silently ignored.

**Types.** ``TableModel`` column types map to SQLite affinities: integers and
booleans -> ``INTEGER``, floats -> ``REAL``, strings/JSON -> ``TEXT`` and
timestamps -> ``TEXT`` holding naive-UTC ``YYYY-MM-DD HH:MM:SS.ffffff`` (always
the same width, so lexicographic order is time order and ``=``/``<``/``max()``
behave). Values are formatted on the way in (query parameters and inserts) and
every result string that has exactly that shape is parsed back to a
``datetime`` on the way out, so callers see the same row shapes as on the
other backends (including ``max(timestamp)`` aggregates, which carry no
declared column type for a converter to hook on).

Dedup is the PostgreSQL-shaped ``INSERT ... ON CONFLICT(<pk>) DO UPDATE ...
WHERE <table>.<version> <= excluded.<version>`` (SQLite >= 3.24).
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from detectkit.core.models import TableModel
from detectkit.database._sql_manager import SQLDatabaseManager
from detectkit.utils.datetime_utils import to_naive_utc

_MIN_SQLITE_VERSION = (3, 24, 0)

_PYFORMAT_PARAM_RE = re.compile(r"%\((\w+)\)s")
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d{1,6})?$")
_TS_FORMAT = "%Y-%m-%d %H:%M:%S.%f"


def format_timestamp(value: datetime) -> str:
    """Canonical fixed-width naive-UTC text form of a datetime."""
    naive = to_naive_utc(value) if value.tzinfo is not None else value
    assert naive is not None
    return naive.strftime(_TS_FORMAT)


def _to_param(value: Any) -> Any:
    if isinstance(value, datetime):
        return format_timestamp(value)
    if isinstance(value, bool):
        return int(value)
    return value


def _from_result(value: Any) -> Any:
    if isinstance(value, str) and len(value) <= 26 and _TS_RE.match(value):
        try:
            return datetime.strptime(value if "." in value else value + ".0", _TS_FORMAT)
        except ValueError:
            return value
    return value


def _expand_params(sql: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Translate ``%(name)s`` to ``:name``; expand tuple/list values to ``(:n_0, :n_1)``."""
    flat: dict[str, Any] = {}
    for key, val in params.items():
        if isinstance(val, tuple | list):
            flat[key] = [_to_param(v) for v in val]
        else:
            flat[key] = _to_param(val)

    out: dict[str, Any] = {}

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        val = flat[name]
        if isinstance(val, list):
            if not val:
                return "(NULL)"
            names = []
            for i, item in enumerate(val):
                out[f"{name}__{i}"] = item
                names.append(f":{name}__{i}")
            return "(" + ", ".join(names) + ")"
        out[name] = val
        return f":{name}"

    return _PYFORMAT_PARAM_RE.sub(repl, sql), out


class _SQLiteCursorAdapter:
    """DB-API-shaped cursor: placeholder translation + result parsing."""

    def __init__(self, connection: _SQLiteConnectionAdapter) -> None:
        self._connection = connection
        self._cur = connection.raw.cursor()

    def __enter__(self) -> _SQLiteCursorAdapter:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._cur.close()

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> _SQLiteCursorAdapter:
        self._connection._begin_for(sql)
        if params:
            sql, params = _expand_params(sql, params)
            self._cur.execute(sql, params)
        else:
            self._cur.execute(sql)
        return self

    def executemany(self, sql: str, seq_of_tuples: list[tuple[Any, ...]]) -> _SQLiteCursorAdapter:
        self._connection._begin_for(sql)
        self._cur.executemany(sql, [tuple(_to_param(v) for v in row) for row in seq_of_tuples])
        return self

    @property
    def description(self) -> Any:
        return self._cur.description

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [tuple(_from_result(v) for v in row) for row in self._cur.fetchall()]

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount


class _SQLiteConnectionAdapter:
    """DB-API-shaped connection with lazy explicit write transactions.

    The connection runs in autocommit (``isolation_level=None``). A plain read
    statement runs outside any transaction; the first write opens a
    ``BEGIN IMMEDIATE`` (so a busy writer is waited on by ``busy_timeout``
    right there, never as a mid-transaction lock upgrade failure), and
    ``commit()`` / ``rollback()`` close it.
    """

    def __init__(self, raw: sqlite3.Connection) -> None:
        self.raw = raw
        self._in_transaction = False

    def _begin_for(self, sql: str) -> None:
        if self._in_transaction:
            return
        head = sql.lstrip()[:8].upper()
        if head.startswith(("SELECT", "WITH", "PRAGMA", "EXPLAIN")):
            return
        self.raw.execute("BEGIN IMMEDIATE")
        self._in_transaction = True

    def cursor(self) -> _SQLiteCursorAdapter:
        return _SQLiteCursorAdapter(self)

    def commit(self) -> None:
        if self._in_transaction:
            self.raw.execute("COMMIT")
            self._in_transaction = False

    def rollback(self) -> None:
        if self._in_transaction:
            self.raw.execute("ROLLBACK")
            self._in_transaction = False

    def close(self) -> None:
        self.raw.close()


class SQLiteDatabaseManager(SQLDatabaseManager):
    """SQLite (WAL) implementation of :class:`BaseDatabaseManager`.

    Args:
        path: Database file path (created, with its parent directory, if it
            doesn't exist) or ``":memory:"`` (tests only: state is lost when
            the process exits, which breaks resume-from-last-timestamp).
        busy_timeout: Seconds a writer waits for another process's write
            lock before failing (default 30).
        read_only: Open via ``file:<path>?mode=ro``; never creates the file
            and runs no DDL or pragma.
        settings: Unused (kept for signature parity with other managers).
        ensure_locations: When False, a strict read-only probe: forces a
            read-only open for a real file path, so connecting can never
            create the state file.

    Raises:
        ImportError: If the interpreter's SQLite is older than 3.24.
        ValueError: If ``path`` is empty.
    """

    _TYPE_MAP = {
        "datetime": "TEXT",
        "float": "REAL",
        "int": "INTEGER",
        "bool": "INTEGER",
        "string": "TEXT",
    }

    def __init__(
        self,
        path: str,
        busy_timeout: float = 30.0,
        read_only: bool = False,
        settings: dict[str, Any] | None = None,
        ensure_locations: bool = True,
    ) -> None:
        if not path:
            raise ValueError(
                "SQLiteDatabaseManager requires a non-empty `path` (a database file "
                "path, or ':memory:' for a transient, tests-only database)."
            )
        if sqlite3.sqlite_version_info < _MIN_SQLITE_VERSION:
            raise ImportError(
                f"SQLite {sqlite3.sqlite_version} is too old: detectkit needs >= 3.24 "
                "(ON CONFLICT upserts). Upgrade the Python build's SQLite library."
            )
        self._path = path
        self._busy_timeout = float(busy_timeout)
        force_read_only = not ensure_locations and path != ":memory:"
        self._read_only = True if force_read_only else read_only
        super().__init__(
            internal_location="main",
            data_location="main",
            database=path,
            settings=settings,
            ensure_locations=ensure_locations,
        )

    def _connect(self) -> Any:
        if self._path == ":memory:":
            raw = sqlite3.connect(
                ":memory:",
                timeout=self._busy_timeout,
                isolation_level=None,
                check_same_thread=False,
            )
        elif self._read_only:
            uri = Path(self._path).resolve().as_uri() + "?mode=ro"
            raw = sqlite3.connect(
                uri,
                uri=True,
                timeout=self._busy_timeout,
                isolation_level=None,
                check_same_thread=False,
            )
        else:
            Path(self._path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
            raw = sqlite3.connect(
                self._path,
                timeout=self._busy_timeout,
                isolation_level=None,
                check_same_thread=False,
            )
        if not self._read_only:
            raw.execute("PRAGMA journal_mode=WAL")
            raw.execute("PRAGMA synchronous=NORMAL")
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute(f"PRAGMA busy_timeout={int(self._busy_timeout * 1000)}")
        if self._read_only:
            # Surface a missing / non-database file at connect, not on first use.
            raw.execute("SELECT 1 FROM sqlite_master LIMIT 1")
        return _SQLiteConnectionAdapter(raw)

    def _ensure_locations(self) -> None:
        # SQLite has no schemas; only the file's parent directory needs to exist.
        if self._read_only or self._path == ":memory:":
            return
        Path(self._path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    def get_full_table_name(self, table_name: str, use_internal: bool = True) -> str:
        return f'"main"."{table_name}"'

    def register_table(self, table_name: str, table_model: TableModel) -> None:
        super().register_table(table_name, table_model)
        bare = table_name.split(".")[-1].strip('"')
        meta = (table_model.primary_key, table_model.version_column)
        self._table_meta[bare] = meta
        self._table_meta[f'"{bare}"'] = meta

    def table_exists(self, table_name: str, schema: str | None = None) -> bool:
        bare = table_name.split(".")[-1].strip('"')
        rows = self.execute_query(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = %(name)s",
            {"name": bare},
        )
        return bool(rows)

    def _coerce(self, value: Any) -> Any:
        coerced = super()._coerce(value)
        if isinstance(coerced, datetime):
            return format_timestamp(coerced)
        return coerced

    def _build_insert_sql(
        self,
        table_name: str,
        columns: list[str],
        primary_key: list[str],
        version_column: str | None,
        conflict_strategy: str,
    ) -> str:
        placeholders = ", ".join(["?"] * len(columns))
        col_list = ", ".join(self._q(c) for c in columns)
        base = f"INSERT INTO {table_name} ({col_list}) VALUES ({placeholders})"

        if conflict_strategy == "fail" or not primary_key:
            return base

        pk_target = f"ON CONFLICT ({', '.join(self._q(c) for c in primary_key)})"
        if conflict_strategy == "ignore" and version_column is None:
            return f"{base} {pk_target} DO NOTHING"

        non_pk = [c for c in columns if c not in primary_key]
        if not non_pk:
            return f"{base} {pk_target} DO NOTHING"

        set_clause = ", ".join(f"{self._q(c)} = excluded.{self._q(c)}" for c in non_pk)
        stmt = f"{base} {pk_target} DO UPDATE SET {set_clause}"
        # Versioned "ignore" == last-writer-wins (mirrors ReplacingMergeTree).
        if version_column is not None and conflict_strategy == "ignore":
            bare = table_name.split(".")[-1]
            ver = self._q(version_column)
            stmt += f" WHERE {bare}.{ver} <= excluded.{ver}"
        return stmt

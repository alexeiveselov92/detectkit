"""DuckDB database manager implementation.

Implements :class:`BaseDatabaseManager` for `DuckDB <https://duckdb.org/>`_ on
top of the shared :class:`SQLDatabaseManager`. DuckDB is an **in-process,
single-file** analytical database — there is no server, no host/port/user/
password, and no notion of a client connecting over the network; the
"connection" is just a handle onto one on-disk (or in-memory) file. The
internal/data *locations* are DuckDB **schemas** inside that one file,
created with ``CREATE SCHEMA IF NOT EXISTS`` (``main`` always exists and is
never explicitly created).

**MotherDuck.** The same manager also speaks `MotherDuck
<https://motherduck.com/>`_ — DuckDB's serverless cloud service — through the
same ``duckdb`` client: a ``path`` of the form ``md:<database>`` attaches the
named MotherDuck database (the ``motherduck`` core extension autoloads on
first use; the first connect downloads it, so it needs network access). Auth
is a service token, passed as the ``motherduck_token`` connect config (the
profile's ``motherduck_token`` field) — when unset, the extension itself
falls back to a ``motherduck_token`` environment variable. Everything below
the connect is identical: same SQL surface, same ``ON CONFLICT`` upsert, same
internal-tables flow. The **local-file operational caveats do not apply** to
``md:`` paths — MotherDuck is a served database, so multiple processes
(`dtk ui` + a concurrently spawned `dtk run`) can hold connections at once;
the single-writer rule below is a property of local files only. One
asymmetry: MotherDuck does not support DuckDB's ``read_only=True`` attach
flag, so the strict read-only probe (``ensure_locations=False``) skips the
forced read-only for ``md:`` paths — its purpose there (preventing a missing
local *file* from being created as a connect side effect) doesn't apply to a
served database; the probe still runs no DDL.

**Operational model — read this before pointing a scheduled `dtk run` and a
long-lived `dtk ui` at the same file.** (Local files only — ``md:`` paths
are served and have no single-writer rule.) A DuckDB file is held read-write
by **one process at a time**: a second *process* attempting a read-write
attach fails. (Within the single writing process DuckDB itself allows further
connections — they share the cached database instance and may write
concurrently under MVCC with optimistic-conflict errors, and a same-process
``read_only=True`` attach fails on the config mismatch rather than the lock —
but every detectkit entry point runs in its own process, so the process rule
is the one that matters in practice.) Multiple *processes* may open the file
as **readers**, but only when every one of them opens with
``read_only=True`` — a reader process and the writer process cannot coexist.
Concretely:
`dtk ui` holds a long-lived connection for the lifetime of its localhost
server, so a `dtk run`/`dtk autotune`/`dtk clean` invoked against the *same*
DuckDB file while `dtk ui` is open will fail to connect (or vice versa, if
`dtk ui` is started second). The supported pattern is **run-then-look**: run
the pipeline to completion (closing its connection), *then* open `dtk ui` (or
any other reader) against the resulting file — not both at once. This is a
property of the storage engine, not a detectkit limitation.

DuckDB's Python API does not accept ``pyformat`` (``%(name)s``) placeholders
the way psycopg2/pymysql do — it takes ``$name`` for named parameters and
``?`` for positional ones, and it autocommits every statement instead of
requiring an explicit ``commit()``. Reusing :class:`SQLDatabaseManager`'s
DB-API-2.0-shaped flow (hand-written ``%(name)s`` queries throughout
``detectkit/database/internal_tables/``, ``cursor()`` as a context manager,
explicit ``commit()``/``rollback()`` bracketing multi-statement operations)
without forking it therefore requires a small **DB-API adapter** in front of
``duckdb.connect(...)`` — see :class:`_DuckDBConnectionAdapter` and
:class:`_DuckDBCursorAdapter` below. It is the one seam that makes the shared
base class (and every internal-tables query, written once against the
pyformat/cursor contract) work against DuckDB completely unmodified.

Dedup for the ``ReplacingMergeTree`` tables is reproduced the same way as
PostgreSQL: an enforced primary key plus a version-aware
``INSERT ... ON CONFLICT DO UPDATE ... WHERE <table>.<version> <= excluded.<version>``
(DuckDB's ``ON CONFLICT`` syntax mirrors PostgreSQL's — the "existing row"
qualifier in the ``WHERE`` clause is the bare table name, verified against a
real DuckDB engine, same as PostgreSQL; no dialect deviation was needed).
DuckDB's cursor does not report a reliable ``rowcount`` for ``DELETE``
(always ``-1``); a ``DELETE`` instead returns a one-row result set shaped
``(deleted_count,)``, so :meth:`DuckDBDatabaseManager.delete_rows` is
overridden to read that row instead of trusting ``cursor.rowcount``.
"""

from __future__ import annotations

import re
from typing import Any

from detectkit.database._sql_manager import SQLDatabaseManager

try:
    import duckdb

    DUCKDB_AVAILABLE = True
except ImportError:
    DUCKDB_AVAILABLE = False

# Rewrites hand-written `%(name)s` (pyformat) placeholders into DuckDB's
# `$name` named-parameter syntax. Used only on the `execute()` path — the
# insert path (`_build_insert_sql`) emits `?` (qmark) placeholders directly,
# so it never needs translation.
_PYFORMAT_PARAM_RE = re.compile(r"%\((\w+)\)s")


class _DuckDBCursorAdapter:
    """DB-API-2.0-shaped cursor over a shared :class:`_DuckDBConnectionAdapter`.

    DuckDB's ``DuckDBPyConnection`` already exposes ``execute``/``fetchall``/
    ``description`` directly (it plays the role of both connection and
    cursor), so this adapter does not open a separate native DuckDB cursor —
    it forwards every call onto the *same* underlying connection its parent
    :class:`_DuckDBConnectionAdapter` wraps, which is what lets an explicit
    transaction started by one statement stay open for a later statement
    issued through a different ``with conn.cursor() as cur:`` block (e.g. the
    DELETE-then-INSERT pair in ``upsert_record``).
    """

    def __init__(self, connection: _DuckDBConnectionAdapter) -> None:
        self._connection = connection
        self._rowcount = -1

    def __enter__(self) -> _DuckDBCursorAdapter:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        return None

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> _DuckDBCursorAdapter:
        """Execute *sql*, translating any ``%(name)s`` placeholders to ``$name``."""
        self._connection._begin_if_needed()
        raw = self._connection.raw
        if params:
            translated = _PYFORMAT_PARAM_RE.sub(r"$\1", sql)
            raw.execute(translated, params)
        else:
            raw.execute(sql)
        self._rowcount = -1
        return self

    def executemany(self, sql: str, seq_of_tuples: list[tuple[Any, ...]]) -> _DuckDBCursorAdapter:
        """Execute *sql* once per row of ``?``-placeholder tuples.

        ``sql`` is expected to already use ``?`` (qmark) placeholders — the
        shape :meth:`DuckDBDatabaseManager._build_insert_sql` emits — so no
        placeholder translation happens here.
        """
        self._connection._begin_if_needed()
        rows = list(seq_of_tuples)
        self._connection.raw.executemany(sql, rows)
        self._rowcount = len(rows)
        return self

    @property
    def description(self) -> Any:
        return self._connection.raw.description

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._connection.raw.fetchall())

    @property
    def rowcount(self) -> int:
        return self._rowcount


class _DuckDBConnectionAdapter:
    """DB-API-2.0-shaped connection wrapping one ``duckdb.DuckDBPyConnection``.

    DuckDB autocommits every statement by default, but the shared
    :class:`SQLDatabaseManager` flow relies on ``commit()``/``rollback()``
    bracketing multi-statement operations (``upsert_record`` = DELETE +
    INSERT must be atomic). This adapter gives the connection **lazy
    explicit transactions**: the first statement issued after a
    ``commit()``/``rollback()`` (or on a fresh connection) opens a
    transaction; ``commit()``/``rollback()`` close it (a no-op when no
    transaction is open, mirroring a plain DB-API connection that was never
    written to).
    """

    def __init__(self, raw: Any) -> None:
        self.raw = raw
        self._in_transaction = False

    def _begin_if_needed(self) -> None:
        if not self._in_transaction:
            self.raw.begin()
            self._in_transaction = True

    def cursor(self) -> _DuckDBCursorAdapter:
        return _DuckDBCursorAdapter(self)

    def commit(self) -> None:
        if self._in_transaction:
            self.raw.commit()
            self._in_transaction = False

    def rollback(self) -> None:
        if self._in_transaction:
            self.raw.rollback()
            self._in_transaction = False

    def close(self) -> None:
        self.raw.close()


class DuckDBDatabaseManager(SQLDatabaseManager):
    """DuckDB implementation of :class:`BaseDatabaseManager`.

    DuckDB is an in-process, single-file analytical database: one
    ``DuckDBDatabaseManager`` instance owns one connection onto one file (or
    ``:memory:``), there is no server, and the file is held read-write by
    one **process** at a time. See the module docstring for the full
    operational model (one read-write process at a time; reader processes
    need ``read_only=True``; `dtk ui` and a concurrently spawned `dtk run`
    against the same file will conflict — run-then-look, not both at once).

    Args:
        path: Path to the DuckDB database file (created if it doesn't exist),
            the literal string ``":memory:"`` for a transient in-process
            database, or ``"md:<database>"`` for a MotherDuck cloud database
            (see the module docstring). ``:memory:`` is **tests/preview-only**
            — its state is not persisted to disk and is lost when the process
            exits, which breaks detectkit's resume-from-last-timestamp
            idempotency across runs; use a real file path (or ``md:``) for
            anything but a one-off test.
        internal_schema: Schema for internal ``_dtk_*`` tables.
        data_schema: Schema for user data tables. Defaults to ``"main"``,
            DuckDB's always-present default schema.
        read_only: Open the file read-only (local files only — MotherDuck
            does not support a read-only attach). Required when another
            process already holds the file read-write (DuckDB allows many
            concurrent *readers*, never a reader alongside a writer). A
            read-only connection cannot create schemas/tables, so it assumes
            the internal/data schemas already exist.
        motherduck_token: MotherDuck service token, sent as the
            ``motherduck_token`` connect config for ``md:`` paths (ignored
            for local paths). Unset -> the ``motherduck`` extension falls
            back to the ``motherduck_token`` environment variable.
        settings: Extra ``duckdb.connect`` ``config`` options (e.g.
            ``{"memory_limit": "512MB"}``); merged over the token, so an
            explicit ``settings["motherduck_token"]`` wins.
        ensure_locations: When False, skip creating the internal/data
            schemas as a side effect of connecting (a strict read-only
            probe — see
            :class:`~detectkit.database._sql_manager.SQLDatabaseManager`)
            **and** force a read-only attach regardless of ``read_only``,
            for a real file path. Skipping schema creation alone is not
            enough for DuckDB: a plain read-write ``duckdb.connect`` against
            a *missing* file path creates that file as a side effect of
            connecting, before any DDL runs — forcing ``read_only=True``
            is what actually prevents that. ``":memory:"`` is exempted from
            the forced read-only attach (it has no file to create, and
            DuckDB rejects a read-only in-memory connection outright).

    Raises:
        ImportError: If the ``duckdb`` package is not installed.
        ValueError: If ``path`` is empty/falsy.
    """

    _TYPE_MAP = {
        "datetime": "TIMESTAMP",
        "float": "DOUBLE",
        "int": "BIGINT",
        "bool": "BOOLEAN",
        "string": "VARCHAR",
    }

    def __init__(
        self,
        path: str,
        internal_schema: str = "detectkit",
        data_schema: str = "main",
        read_only: bool = False,
        motherduck_token: str | None = None,
        settings: dict[str, Any] | None = None,
        ensure_locations: bool = True,
    ) -> None:
        if not DUCKDB_AVAILABLE:
            raise ImportError(
                "duckdb is not installed. Install with: pip install detectkit[duckdb]"
            )
        if not path:
            raise ValueError(
                "DuckDBDatabaseManager requires a non-empty `path` (a database file "
                "path, ':memory:' for a transient, tests/preview-only in-process "
                "database whose state is lost between runs, or 'md:<database>' for "
                "a MotherDuck cloud database)."
            )
        self._is_motherduck = path.startswith("md:")
        self._motherduck_token = motherduck_token
        # `ensure_locations=False` is a strict read-only PROBE (see
        # `SQLDatabaseManager.__init__`): skipping `_ensure_locations()` is
        # not enough on its own for DuckDB, because a plain read-write
        # `duckdb.connect` against a MISSING file creates that file as a
        # side effect of connecting, before any DDL runs. Force a read-only
        # attach so the connect itself can never create the file/schemas.
        # ":memory:" is exempted — it has no file to create in the first
        # place, and DuckDB rejects a read-only in-memory connection outright
        # (`CatalogException: Cannot launch in-memory database in read-only
        # mode!`), so forcing it there would break rather than protect.
        # "md:" paths are exempted for the same shape of reason: there is no
        # local file to create as a connect side effect (MotherDuck is a
        # served database), and MotherDuck does not support the read-only
        # attach flag — the probe still runs no DDL.
        force_read_only = not ensure_locations and path != ":memory:" and not self._is_motherduck
        self._read_only = True if force_read_only else read_only
        # Kept separately (and typed `str`, not `str | None`) from the base
        # class's `self._database` so `_connect()` doesn't need to narrow an
        # Optional it knows — by the ValueError check above — can't be None.
        self._path = path
        self._catalog_name: str | None = None  # resolved on first use (see _catalog)
        # host/port/user/password are meaningless for an in-process, file-backed
        # database and are deliberately not part of this constructor's signature;
        # the base class keeps its own defaults for them unused.
        super().__init__(
            internal_location=internal_schema,
            data_location=data_schema,
            database=path,
            settings=settings,
            ensure_locations=ensure_locations,
        )

    def _connect(self) -> Any:
        config = dict(self._settings or {})
        if self._is_motherduck and self._motherduck_token:
            # `settings` merges over the token (an explicit
            # settings["motherduck_token"] wins), mirroring the Snowflake
            # manager's settings-over-pin precedence.
            config = {"motherduck_token": self._motherduck_token, **config}
        raw = duckdb.connect(self._path, read_only=self._read_only, config=config)
        return _DuckDBConnectionAdapter(raw)

    def get_full_table_name(self, table_name: str, use_internal: bool = True) -> str:
        """``"<catalog>".<schema>.<table>``: always qualified by the attached catalog.

        DuckDB names a file's catalog after the file, so ``detectkit.duckdb`` holding
        the default ``detectkit`` schema made every ``detectkit.<table>`` ambiguous
        (``Binder Error: Ambiguous reference to catalog or schema``) — the exact
        setup ``dtk init --db-type duckdb`` and the docs' DuckDB profiles use
        (issue #152). The catalog part removes the ambiguity for any file name.
        """
        location = self.internal_location if use_internal else self.data_location
        return f"{self._catalog()}.{location}.{table_name}"

    def _catalog(self) -> str:
        if self._catalog_name is None:
            rows = self.execute_query("SELECT current_database() AS name")
            self._catalog_name = '"' + str(rows[0]["name"]).replace('"', '""') + '"'
        return self._catalog_name

    def _ensure_locations(self) -> None:
        if self._read_only:
            # DDL is rejected on a read-only attachment; the schemas must
            # already exist, created by an earlier read-write connection.
            return
        for location in (self._internal_location, self._data_location):
            if location == "main":
                continue  # DuckDB's default schema always exists.
            self.execute_query(f"CREATE SCHEMA IF NOT EXISTS {location}")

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
        # Versioned "ignore" == last-writer-wins: only overwrite when the
        # incoming row's version is newer-or-equal (mirrors ReplacingMergeTree).
        # Verified against a real DuckDB engine: like PostgreSQL, the existing
        # row in the DO UPDATE ... WHERE clause is referenced by the bare table
        # name (no special alias needed), so no dialect deviation from
        # postgres_manager.py's shape.
        if version_column is not None and conflict_strategy == "ignore":
            bare = table_name.split(".")[-1]
            ver = self._q(version_column)
            stmt += f" WHERE {bare}.{ver} <= excluded.{ver}"
        return stmt

    def delete_rows(
        self,
        table_name: str,
        where_clause: str,
        params: dict[str, Any] | None = None,
        sync: bool = False,
    ) -> int:
        """Delete rows with a plain ``DELETE FROM`` (``sync`` is a no-op here).

        Overridden because DuckDB's cursor never reports a usable
        ``rowcount`` for ``DELETE`` (always ``-1``); instead, a ``DELETE``
        returns a one-row result set shaped ``(deleted_count,)``, which this
        reads directly instead of trusting ``cursor.rowcount``.
        """
        try:
            with self._conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM {table_name} WHERE {where_clause}",
                    params if params else None,
                )
                rows = cur.fetchall()
            self._conn.commit()
            return int(rows[0][0]) if rows else 0
        except Exception:
            self._conn.rollback()
            raise

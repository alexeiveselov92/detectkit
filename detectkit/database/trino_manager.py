"""Trino **source-only** database manager.

Trino is supported as a hybrid-mode *source* (a metric's ``load`` SQL runs
against it) but **not** as a state backend: it implements only the minimal
:class:`~detectkit.database.source_manager.SourceDatabaseManager` contract
(connect + :meth:`execute_query` + :meth:`close`), with no DDL, upsert, lock or
internal-table machinery. :meth:`ProfileConfig.create_manager` refuses a
``trino`` profile as state and routes it here via
:meth:`ProfileConfig.create_source_manager`; the ``_dtk_*`` state lives in a
cheaper local backend (DuckDB/PostgreSQL/ClickHouse).

Behaviors that are deliberate and load-bearing:

- **Eager connect with a probe.** ``trino.dbapi.connect`` performs no network
  I/O, so construction runs a ``SELECT 1`` probe — a bad host, port, scheme or
  credentials fails fast at hybrid-pool build, like every other backend. The
  probe also carries ``catalog`` / ``schema`` / ``settings``, so a wrong
  session property surfaces immediately. A failed probe closes the connection.
- **Auth.** None (default), ``password`` (HTTP basic) or ``jwt_token`` (bearer).
  Trino only accepts credentials over TLS, so ``http_scheme`` defaults to
  ``https`` when either is set and ``http`` otherwise; the client itself
  refuses credentials over plain http.
- **Session properties.** The profile ``settings`` dict is sent as Trino
  session properties (e.g. ``query_max_run_time``).
- **Timestamps.** ``timestamp`` columns come back naive and are taken verbatim
  as UTC; ``timestamp with time zone`` comes back tz-aware and the loader
  converts it to naive UTC.
- **No column-name folding.** Trino lowercases *unquoted identifiers* in the
  query, so bare columns arrive lowercase, but an explicit alias keeps its
  case (``AS Value`` -> ``Value``, verified on a real engine) -- like BigQuery,
  unlike Snowflake. Aliases to ``timestamp`` / ``value`` reach the loader as-is.
"""

from __future__ import annotations

from typing import Any

from detectkit.database.source_manager import SourceDatabaseManager

_DEFAULT_PORT = 8080


class TrinoSourceManager(SourceDatabaseManager):
    """Read-only Trino connection for hybrid-mode source profiles.

    Args:
        host: Coordinator host
        port: Coordinator port (default 8080)
        user: Trino user (identity for the session; not a secret)
        password: HTTP basic password (requires https)
        jwt_token: JWT bearer token (requires https; the profile validator
            rejects setting it together with ``password``)
        catalog: Session default catalog
        schema: Session default schema
        http_scheme: ``"http"`` or ``"https"``; default ``https`` when
            credentials are set, else ``http``
        verify: TLS verification: ``True`` / ``False`` or a CA bundle path
        settings: Trino session properties
    """

    def __init__(
        self,
        host: str,
        port: int | None = None,
        user: str = "detectkit",
        password: str | None = None,
        jwt_token: str | None = None,
        catalog: str | None = None,
        schema: str | None = None,
        http_scheme: str | None = None,
        verify: bool | str = True,
        settings: dict[str, Any] | None = None,
    ) -> None:
        try:
            import trino.dbapi
        except ImportError as exc:
            raise ImportError(
                "trino is not installed. Install with: pip install 'detectkit[trino]'"
            ) from exc

        self._host = host
        self._port = port if port is not None else _DEFAULT_PORT
        self._user = user
        self._password = password
        self._jwt_token = jwt_token
        self._catalog = catalog
        self._schema = schema
        self._http_scheme = http_scheme
        self._verify = verify
        self._settings = settings or {}

        self._closed = False
        self._conn = trino.dbapi.connect(**self._connect_kwargs())
        try:
            self.execute_query("SELECT 1")
        except Exception:
            self.close()
            raise

    def _connect_kwargs(self) -> dict[str, Any]:
        """Build ``trino.dbapi.connect(...)`` kwargs without connecting."""
        has_auth = bool(self._password) or bool(self._jwt_token)
        scheme = self._http_scheme or ("https" if has_auth else "http")
        kwargs: dict[str, Any] = {
            "host": self._host,
            "port": self._port,
            "user": self._user,
            "http_scheme": scheme,
            "verify": self._verify,
        }
        if self._jwt_token:
            from trino.auth import JWTAuthentication

            kwargs["auth"] = JWTAuthentication(self._jwt_token)
        elif self._password:
            from trino.auth import BasicAuthentication

            kwargs["auth"] = BasicAuthentication(self._user, self._password)
        if self._catalog is not None:
            kwargs["catalog"] = self._catalog
        if self._schema is not None:
            kwargs["schema"] = self._schema
        if self._settings:
            kwargs["session_properties"] = dict(self._settings)
        return kwargs

    def execute_query(
        self, query: str, params: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Execute a read query and return all rows as column-keyed dicts.

        Query parameters are rejected: the loader renders SQL param-less and
        the Trino client only supports positional ``?`` parameters.
        """
        if params:
            raise ValueError("TrinoSourceManager does not support query parameters")
        cursor = self._conn.cursor()
        try:
            cursor.execute(query)
            rows = cursor.fetchall()
            if cursor.description is None:
                return []
            columns = [col[0] for col in cursor.description]
            return [dict(zip(columns, row, strict=True)) for row in rows]
        finally:
            cursor.close()

    def close(self) -> None:
        """Close the connection. Safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        self._conn.close()

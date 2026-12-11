"""The source tables a metric's SQL reads (RFC 0002 phase 1).

Table references are the one piece of lineage worth taking from SQL: syntax is
reliable at that level, unlike measures and filters (which are declared, see
:mod:`detectkit.config.lineage`). Metrics reading one table share a common cause —
a late or broken upstream table shows up as many metrics going no-data together.

Parsing uses the optional ``sqlglot`` (the ``[osi]`` extra), imported lazily. The
Jinja the loader renders (``{{ dtk_start_time }}`` …) is neutralized first. Anything
that doesn't parse yields an error message, never a guess.
"""

from __future__ import annotations

import re
from typing import Any

# profile type -> sqlglot dialect
_DIALECTS = {
    "clickhouse": "clickhouse",
    "postgres": "postgres",
    "mysql": "mysql",
    "mariadb": "mysql",
    "duckdb": "duckdb",
    "snowflake": "snowflake",
    "bigquery": "bigquery",
    "trino": "trino",
}


class SourcesUnavailable(Exception):
    """The source tables can't be read from this SQL (no sqlglot, or it doesn't parse)."""


def dialect_for(profile_type: str | None) -> str | None:
    return _DIALECTS.get(profile_type or "")


def _neutralize_jinja(sql: str) -> str:
    sql = re.sub(r"\{#.*?#\}", " ", sql, flags=re.S)
    sql = re.sub(r"\{%.*?%\}", " ", sql, flags=re.S)
    return re.sub(r"\{\{.*?\}\}", "1", sql, flags=re.S)


def _sqlglot() -> Any:
    try:
        import sqlglot  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise SourcesUnavailable(
            "reading source tables needs sqlglot: pip install 'detectkit[osi]'"
        ) from exc
    return sqlglot


def source_tables(sql: str, dialect: str | None = None) -> list[str]:
    """Sorted, de-duplicated ``db.table`` names *sql* reads; CTE names excluded.

    Raises :class:`SourcesUnavailable` when sqlglot is missing or the SQL doesn't
    parse in *dialect*.
    """
    sqlglot = _sqlglot()
    from sqlglot import exp  # noqa: PLC0415

    try:
        trees = sqlglot.parse(_neutralize_jinja(sql), read=dialect)
    except Exception as exc:  # noqa: BLE001 - any parser failure means "unknown"
        raise SourcesUnavailable(f"the query doesn't parse ({type(exc).__name__})") from exc
    names: set[str] = set()
    for tree in trees:
        if tree is None:
            continue
        ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
        for table in tree.find_all(exp.Table):
            name = table.name
            if not name or (not table.db and name.lower() in ctes):
                continue
            parts = [p for p in (table.catalog, table.db, name) if p]
            names.add(".".join(parts))
    return sorted(names)

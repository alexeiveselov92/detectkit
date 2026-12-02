"""Structural relations between metrics: declared lineage and shared source tables.

Shared by ``get_related_metrics`` and the anomaly events (RFC 0002). Two metrics are
related by **lineage** when they are in one family (or one is a ratio built on the
other's measure), and by **same source** when their SQL reads a common table that is
not a shared dimension. A table read by more than half of the scope (and by at least
:data:`SHARED_TABLE_MIN` metrics) is a shared dimension — a calendar grid, a users
table — and relates nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from detectkit.config.metric_config import resolve_source_profile

if TYPE_CHECKING:
    from detectkit.config.metric_config import MetricConfig
    from detectkit.control.project import ProjectHandle

SHARED_TABLE_SHARE = 0.5
SHARED_TABLE_MIN = 3


def _source_dialect(project: ProjectHandle, config: MetricConfig) -> str | None:
    from detectkit.semantic.sources import dialect_for  # noqa: PLC0415

    profiles = project.profiles_config
    if profiles is None:
        return None
    name = (
        resolve_source_profile(config.source_profile, project.project_config.source_profile)
        or project.profile_name
        or profiles.default_profile
    )
    try:
        return dialect_for(profiles.get_profile(name).type)
    except Exception:  # noqa: BLE001 - an unknown profile just means "generic SQL"
        return None


def metric_sources(
    project: ProjectHandle, config: MetricConfig
) -> tuple[list[str] | None, str | None]:
    """The tables *config*'s SQL reads, or ``(None, why not)``."""
    from detectkit.semantic.sources import SourcesUnavailable, source_tables  # noqa: PLC0415

    try:
        sql = config.get_query_text(project.project_root)
    except Exception as exc:  # noqa: BLE001 - surfaced as a field
        return None, f"the query can't be read: {exc}"
    try:
        return source_tables(sql, _source_dialect(project, config)), None
    except SourcesUnavailable as exc:
        return None, str(exc)


@dataclass
class SourceIndex:
    """Every metric's source tables, and which tables are shared dimensions."""

    sources: dict[str, tuple[list[str] | None, str | None]] = field(default_factory=dict)
    shared: list[str] = field(default_factory=list)

    def same_source(self, name: str) -> dict[str, list[str]]:
        """Other metrics reading a non-shared table *name* reads: ``{metric: tables}``."""
        mine = set(self.sources.get(name, (None, None))[0] or []) - set(self.shared)
        out: dict[str, list[str]] = {}
        for other in sorted(self.sources):
            if other == name:
                continue
            common = sorted(mine & set(self.sources[other][0] or []))
            if common:
                out[other] = common
        return out


def source_index(project: ProjectHandle, configs: list[MetricConfig]) -> SourceIndex:
    sources = {config.name: metric_sources(project, config) for config in configs}
    readers: dict[str, set[str]] = {}
    for metric, (tables, _err) in sources.items():
        for table in tables or []:
            readers.setdefault(table, set()).add(metric)
    threshold = max(SHARED_TABLE_MIN, SHARED_TABLE_SHARE * len(configs))
    shared = sorted(t for t, who in readers.items() if len(who) > threshold)
    return SourceIndex(sources=sources, shared=shared)


def relation_pairs(
    project: ProjectHandle, configs: list[MetricConfig]
) -> dict[frozenset[str], dict[str, Any]]:
    """Every related pair in *configs*: ``{frozenset({a, b}): {reason, detail}}``.

    ``reason`` is ``lineage`` (one family, or a ratio and its parts) or
    ``same_source`` (a common non-shared table); lineage wins when both hold.
    """
    from detectkit.config.lineage import structural_relations  # noqa: PLC0415

    pairs: dict[frozenset[str], dict[str, Any]] = {}
    index = source_index(project, configs)
    for config in configs:
        for other, tables in index.same_source(config.name).items():
            pairs.setdefault(
                frozenset({config.name, other}), {"reason": "same_source", "tables": tables}
            )
    for config in configs:
        for rel in structural_relations(config.name, configs):
            key = frozenset({config.name, rel["metric"]})
            pairs[key] = {"reason": "lineage", "measure": rel.get("measure")}
    return pairs

"""Structural relations between metrics: declared lineage and shared source tables.

Shared by ``get_related_metrics`` and the anomaly events (RFC 0002). Two metrics are
related by **lineage** when they are in one family (or one is a ratio built on the
other's measure), and by **same source** when their SQL reads a common table that is
not a shared dimension. A table read by more than half of the scope (and by at least
:data:`SHARED_TABLE_MIN` metrics) is a shared dimension — a calendar grid, a users
table — and relates nothing.

``correlation.scope_tags`` (project config) splits the project into **scopes**:
same-source relations and shared dimensions are worked out inside each scope, and
two metrics in no common scope are never same-source related. Declared lineage
ignores scopes. Without ``scope_tags`` the whole project is one scope.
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


def source_index(
    project: ProjectHandle,
    configs: list[MetricConfig],
    sources: dict[str, tuple[list[str] | None, str | None]] | None = None,
) -> SourceIndex:
    """The source index over *configs* (one scope); *sources* reuses parsed SQL."""
    if sources is None:
        sources = {config.name: metric_sources(project, config) for config in configs}
    else:
        sources = {config.name: sources[config.name] for config in configs}
    readers: dict[str, set[str]] = {}
    for metric, (tables, _err) in sources.items():
        for table in tables or []:
            readers.setdefault(table, set()).add(metric)
    threshold = max(SHARED_TABLE_MIN, SHARED_TABLE_SHARE * len(configs))
    shared = sorted(t for t, who in readers.items() if len(who) > threshold)
    return SourceIndex(sources=sources, shared=shared)


def metric_scopes(project: ProjectHandle, config: MetricConfig) -> frozenset[str]:
    """The correlation scopes *config* belongs to (``""`` = the rest scope)."""
    return project.project_config.correlation.scopes_of(config.tags)


def scoped_configs(
    project: ProjectHandle, configs: list[MetricConfig]
) -> dict[str, list[MetricConfig]]:
    """*configs* grouped by scope; one ``""`` scope when no ``scope_tags`` are set."""
    groups: dict[str, list[MetricConfig]] = {}
    for config in configs:
        for scope in sorted(metric_scopes(project, config)):
            groups.setdefault(scope, []).append(config)
    return groups


def scope_peers(project: ProjectHandle, configs: list[MetricConfig]) -> Any:
    """A ``same_scope(a, b) -> bool`` predicate over metric names in *configs*."""
    scopes = {config.name: metric_scopes(project, config) for config in configs}

    def same_scope(a: str, b: str) -> bool:
        return bool(scopes.get(a, frozenset({""})) & scopes.get(b, frozenset({""})))

    return same_scope


def scope_source_indexes(
    project: ProjectHandle, configs: list[MetricConfig]
) -> dict[str, SourceIndex]:
    """One :class:`SourceIndex` per scope, every metric's SQL parsed once."""
    sources = {config.name: metric_sources(project, config) for config in configs}
    return {
        scope: source_index(project, members, sources)
        for scope, members in scoped_configs(project, configs).items()
    }


def relation_pairs(
    project: ProjectHandle, configs: list[MetricConfig]
) -> dict[frozenset[str], dict[str, Any]]:
    """Every related pair in *configs*: ``{frozenset({a, b}): {reason, detail}}``.

    ``reason`` is ``lineage`` (one family, or a ratio and its parts),
    ``same_source`` (a common non-shared table, within a scope) or — only under the
    project's ``correlation.learned_links`` — ``co_anomaly`` (a link ``dtk correlate``
    learned, in either direction). Lineage wins, then same source.
    """
    from detectkit.config.lineage import structural_relations  # noqa: PLC0415

    pairs: dict[frozenset[str], dict[str, Any]] = {}
    for key, evidence in _learned_pairs(project, configs).items():
        pairs[key] = {"reason": "co_anomaly", **evidence}
    for index in scope_source_indexes(project, configs).values():
        for name in index.sources:
            for other, tables in index.same_source(name).items():
                key = frozenset({name, other})
                if pairs.get(key, {}).get("reason") != "same_source":
                    pairs[key] = {"reason": "same_source", "tables": tables}
    for config in configs:
        for rel in structural_relations(config.name, configs):
            key = frozenset({config.name, rel["metric"]})
            pairs[key] = {"reason": "lineage", "measure": rel.get("measure")}
    return pairs


def _learned_pairs(
    project: ProjectHandle, configs: list[MetricConfig]
) -> dict[frozenset[str], dict[str, Any]]:
    """Learned links as undirected pairs (strongest lift kept), when the project opts in."""
    internal = project.internal
    if internal is None or not project.project_config.correlation.learned_links:
        return {}
    names = {config.name for config in configs}
    with project.lock:
        rows = internal.load_metric_links()
    out: dict[frozenset[str], dict[str, Any]] = {}
    for r in rows:
        a, b = r["metric_name"], r["linked_metric"]
        if a not in names or b not in names:
            continue
        key = frozenset({a, b})
        lift = float(r["lift"])
        if key in out and out[key]["lift"] >= lift:
            continue
        out[key] = {
            "from": a,
            "to": b,
            "share": round(float(r["share"]), 4),
            "lift": round(lift, 3),
            "lag_seconds": None if r.get("lag_seconds") is None else float(r["lag_seconds"]),
        }
    return out

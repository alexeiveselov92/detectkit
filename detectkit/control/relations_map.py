"""The project's metric map: how all its metrics relate, in one read (RFC 0002, the web view).

``get_related_metrics`` answers for one metric. This answers for the whole project,
for the web's Families view:

- **families**: the declared ``lineage`` grouped by measure (the total, its slices
  from coarse to fine, and the ratios built on it);
- **unattached**: the metrics with no ``lineage`` (grouping and events can't place them);
- **same_source**: non-shared source tables read by two or more metrics;
- **learned**: the co-anomaly links ``dtk correlate`` stored (advisory, directional);
- **looks_derived**: the "looks derived" lint over 30 days (pairs that move like a
  total and its slice but declare no lineage), only when asked for, since it reads
  every metric's datapoints.

Reads only; nothing here writes or spawns.
"""

from __future__ import annotations

from typing import Any

from detectkit.control.project import ProjectHandle
from detectkit.control.serialize import num_or_none, to_iso


def _families(configs: list[Any]) -> list[dict[str, Any]]:
    from detectkit.config.lineage import build_families  # noqa: PLC0415

    out = []
    for measure, fam in build_families(configs).items():
        members = sorted(fam.members.items(), key=lambda kv: (len(kv[1]), kv[0]))
        out.append(
            {
                "measure": measure,
                "total": next((m for m, sl in members if not sl), None),
                "members": [{"metric": m, "slice": dict(sl)} for m, sl in members],
                "ratios": [{"metric": r, "role": role} for r, role in sorted(fam.ratios.items())],
            }
        )
    return sorted(out, key=lambda f: (-(len(f["members"]) + len(f["ratios"])), f["measure"]))


def _same_source(
    project: ProjectHandle, configs: list[Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    from detectkit.control.relations import scope_source_indexes  # noqa: PLC0415

    readers: dict[str, set[str]] = {}
    shared: set[str] = set()
    for index in scope_source_indexes(project, configs).values():
        shared.update(index.shared)
        for metric, (tables, _err) in index.sources.items():
            for table in tables or []:
                if table not in index.shared:
                    readers.setdefault(table, set()).add(metric)
    groups = [
        {"table": table, "metrics": sorted(who)}
        for table, who in sorted(readers.items())
        if len(who) > 1
    ]
    return groups, sorted(shared)


def _learned(project: ProjectHandle) -> list[dict[str, Any]]:
    internal = project.internal
    if internal is None:
        return []
    with project.lock:
        rows = internal.load_metric_links()
    names = project.metrics_by_name
    return [
        {
            "metric": r["metric_name"],
            "linked_metric": r["linked_metric"],
            "share": num_or_none(r["share"]),
            "lift": num_or_none(r["lift"]),
            "episodes": int(r["episodes"]),
            "co_episodes": int(r["co_episodes"]),
            "lag_seconds": num_or_none(r.get("lag_seconds")),
            "learned_at": to_iso(r.get("created_at")),
        }
        for r in rows
        if r["metric_name"] in names and r["linked_metric"] in names
    ]


def _looks_derived(project: ProjectHandle) -> list[dict[str, Any]]:
    from detectkit.control.queries import lint_project_derived  # noqa: PLC0415

    if project.internal is None or not project.tables_ready:
        return []
    pairs = lint_project_derived(project, "30d")["pairs"]
    return [
        {
            "larger": p.larger,
            "smaller": p.smaller,
            "role": "contained" if "contained" in p.reasons else "moves_together",
            **p.evidence(),
        }
        for p in pairs
    ]


def get_metric_relations(project: ProjectHandle, derived: bool = False) -> dict[str, Any]:
    """Every in-scope metric's place in the project's structure (see the module doc)."""
    configs = [config for _p, config in project.metrics]
    families = _families(configs)
    same_source, shared_tables = _same_source(project, configs)
    independent = [
        sorted(pair)
        for pair in project.project_config.correlation.independent
        if all(n in project.metrics_by_name for n in pair)
    ]
    return {
        "metrics": len(configs),
        "families": families,
        "unattached": sorted(c.name for c in configs if c.lineage is None),
        "same_source": same_source,
        "shared_tables": shared_tables,
        "learned": _learned(project),
        # learned links merge events only under this flag; otherwise they are advisory
        "learned_links_used": bool(project.project_config.correlation.learned_links),
        # declared families fold their alerts into one message only under this block
        "alert_grouping": project.project_config.correlation.alert_grouping is not None,
        "looks_derived": _looks_derived(project) if derived else None,
        "independent": independent,
    }

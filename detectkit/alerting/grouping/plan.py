"""Which metrics of a run are grouped, and how a group picks its lead (RFC 0002 phase 4).

Only declared lineage groups alerts: a metric's group is its lineage family (a
ratio's is its numerator's measure), so every metric belongs to exactly one group.
Same-source and learned links stay on the read side — a statistic that can be wrong
must not silence a page.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from detectkit.config.metric_config import MetricConfig


@dataclass(frozen=True)
class MemberInfo:
    """A grouped metric's place in its family."""

    family: str
    label: str  # "total", "provider=a", "ratio"
    rank: tuple[int, int]  # lower leads: the total, then shallower slices, then ratios


def member_info(config: MetricConfig) -> MemberInfo | None:
    """The metric's family and rank, or ``None`` when it declares no lineage."""
    lineage = config.lineage
    if lineage is None:
        return None
    if lineage.ratio is not None:
        return MemberInfo(family=lineage.family, label="ratio", rank=(2, 0))
    if not lineage.slice:
        return MemberInfo(family=lineage.family, label="total", rank=(0, 0))
    label = ", ".join(f"{k}={v}" for k, v in lineage.slice.items())
    return MemberInfo(family=lineage.family, label=label, rank=(1, len(lineage.slice)))


def plan_alert_groups(configs: Iterable[MetricConfig]) -> dict[str, MemberInfo]:
    """The metrics of this run whose alerts go through the grouping buffer.

    A metric is grouped when it declares lineage, hasn't opted out
    (``alert_grouping: false``) and at least one other such metric of its family
    runs too. Every other metric alerts exactly as without grouping, at the moment
    its alert step decides.
    """
    infos: dict[str, MemberInfo] = {}
    for config in configs:
        if not config.alert_grouping:
            continue
        info = member_info(config)
        if info is not None:
            infos[config.name] = info
    sizes = Counter(info.family for info in infos.values())
    return {name: info for name, info in infos.items() if sizes[info.family] > 1}

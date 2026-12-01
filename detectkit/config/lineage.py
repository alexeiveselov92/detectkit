"""Metric lineage: what a metric counts and which part of it (RFC 0002 phase 1).

A metric may declare its **structure** so that the platform never has to guess it:

    ```yaml
    lineage:
      measure: purchases_completed   # what is counted, independent of slicing
      slice: {provider: a}           # the filter that makes this metric a part of it
    ```

    ```yaml
    lineage:
      ratio: {numerator: sessions_started, denominator: active_users}
    ```

Metrics that share a ``measure`` form a **family**: ``slice: {}`` is the total, a
slice whose filter strictly contains another's is its child, slices that neither
contain one another are siblings. A ratio joins the families of its numerator and
denominator as a *derived* member.

Lineage is declared, never inferred: a total and a minor slice of it correlate no
more than genuinely different measures do (Case C-003), so statistics can't be the
source of truth. It is **metadata** — never hashed into a detector or alert-config
id, never read by load/detect/alert. :func:`check_lineage` validates a set of
metrics at project load: duplicate definitions and two spellings of one slice key
are errors, and a project's ``lineage: required`` makes a metric without the block
an error too (the guarantee for generated metrics).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if TYPE_CHECKING:
    from detectkit.config.metric_config import MetricConfig


def _text(value: Any, what: str) -> str:
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
        raise ValueError(f"{what} must be a string")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{what} must not be empty")
    return text


class RatioLineage(BaseModel):
    """A ratio's parts, each named by its measure."""

    model_config = ConfigDict(extra="forbid")

    numerator: str = Field(description="The measure on top of the ratio")
    denominator: str = Field(description="The measure below the ratio")

    @field_validator("numerator", "denominator", mode="before")
    @classmethod
    def _non_empty(cls, v: Any) -> str:
        return _text(v, "ratio numerator/denominator")


class LineageConfig(BaseModel):
    """What a metric counts (``measure`` + ``slice``) or how it is derived (``ratio``)."""

    model_config = ConfigDict(extra="forbid")

    measure: str | None = Field(
        default=None, description="What is counted, independent of how it is sliced"
    )
    slice: dict[str, str] = Field(
        default_factory=dict,
        description="The filter that makes this metric a part of the measure ({} = the total)",
    )
    ratio: RatioLineage | None = Field(
        default=None, description="A ratio of two measures (instead of measure + slice)"
    )

    @field_validator("measure", mode="before")
    @classmethod
    def _measure_text(cls, v: Any) -> str | None:
        return None if v is None else _text(v, "lineage.measure")

    @field_validator("slice", mode="before")
    @classmethod
    def _slice_text(cls, v: Any) -> dict[str, str]:
        if v is None:
            return {}
        if not isinstance(v, dict):
            raise ValueError("lineage.slice must be a mapping of dimension: value")
        return {
            _text(k, "a lineage.slice dimension"): _text(val, f"lineage.slice.{k}")
            for k, val in v.items()
        }

    @model_validator(mode="after")
    def _one_shape(self) -> LineageConfig:
        if (self.measure is None) == (self.ratio is None):
            raise ValueError("lineage needs exactly one of `measure` or `ratio`")
        if self.ratio is not None and self.slice:
            raise ValueError("lineage.slice applies to a `measure`, not to a `ratio`")
        return self

    @property
    def family(self) -> str:
        """The family this metric belongs to (a ratio's: its numerator's)."""
        if self.ratio is not None:
            return self.ratio.numerator
        assert self.measure is not None
        return self.measure

    def to_public(self) -> dict[str, Any]:
        """The JSON shape the read tools return."""
        if self.ratio is not None:
            return {
                "ratio": {"numerator": self.ratio.numerator, "denominator": self.ratio.denominator}
            }
        return {"measure": self.measure, "slice": dict(self.slice)}


# ── families ────────────────────────────────────────────────────────────────


def _norm(text: str) -> str:
    """How two spellings of one slice key compare: case, `-`, `_` and spaces ignored."""
    return re.sub(r"[\s_\-]+", "", text).lower()


@dataclass
class Family:
    """The metrics of one measure, plus the ratios built on it."""

    measure: str
    members: dict[str, dict[str, str]] = field(default_factory=dict)  # metric -> slice
    ratios: dict[str, str] = field(default_factory=dict)  # ratio metric -> numerator|denominator


def build_families(configs: Iterable[MetricConfig]) -> dict[str, Family]:
    """Every family declared by *configs*, keyed by measure (insertion-ordered)."""
    families: dict[str, Family] = {}
    for config in configs:
        lin = config.lineage
        if lin is None:
            continue
        if lin.ratio is not None:
            for role, measure in (
                ("numerator", lin.ratio.numerator),
                ("denominator", lin.ratio.denominator),
            ):
                families.setdefault(measure, Family(measure)).ratios[config.name] = role
        else:
            assert lin.measure is not None
            families.setdefault(lin.measure, Family(lin.measure)).members[config.name] = dict(
                lin.slice
            )
    return families


@dataclass
class LineageReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def lineage_report(
    pairs: Iterable[tuple[Path, MetricConfig]], *, required: bool = False
) -> LineageReport:
    """Validate the lineage of a set of metrics; nothing is raised."""
    report = LineageReport()
    pairs = list(pairs)
    where = {config.name: path for path, config in pairs}

    if required:
        for path, config in pairs:
            if config.lineage is None:
                report.errors.append(
                    f"metric '{config.name}' ({path}) has no `lineage` block, and the project "
                    "sets `lineage: required`. Declare what it counts "
                    "(`lineage: {measure: ..., slice: {...}}`, or `{measure: <its own name>}` "
                    "for a standalone metric)."
                )

    families = build_families(config for _p, config in pairs)
    for family in families.values():
        seen: dict[tuple[tuple[str, str], ...], str] = {}
        for name, sl in family.members.items():
            key = tuple(sorted(sl.items()))
            if key in seen:
                shown = ", ".join(f"{k}={v}" for k, v in key) or "the total"
                report.errors.append(
                    f"duplicate lineage: '{seen[key]}' ({where[seen[key]]}) and '{name}' "
                    f"({where[name]}) both declare measure '{family.measure}', slice {shown}. "
                    "Two metrics counting the same thing would alert twice for one event."
                )
            else:
                seen[key] = name
        spellings: dict[str, set[str]] = {}
        values: dict[tuple[str, str], set[str]] = {}
        for sl in family.members.values():
            for k, v in sl.items():
                spellings.setdefault(_norm(k), set()).add(k)
                values.setdefault((_norm(k), _norm(v)), set()).add(v)
        for variants in spellings.values():
            if len(variants) > 1:
                report.errors.append(
                    f"measure '{family.measure}' spells one slice dimension "
                    f"{len(variants)} ways: {', '.join(sorted(variants))}. Use one spelling, "
                    "or the slices can't be compared."
                )
        for (kn, _vn), variants in values.items():
            if len(variants) > 1:
                key_name = sorted(spellings[kn])[0]
                report.errors.append(
                    f"measure '{family.measure}', dimension '{key_name}': one value spelled "
                    f"{len(variants)} ways ({', '.join(sorted(variants))})."
                )
        if family.ratios and not family.members:
            users = ", ".join(sorted(family.ratios))
            report.warnings.append(
                f"measure '{family.measure}' is used by the ratio(s) {users} but no metric "
                "in this set declares it."
            )
    return report


def check_lineage(pairs: Iterable[tuple[Path, MetricConfig]], *, required: bool = False) -> None:
    """Raise ``ValueError`` listing every lineage error in *pairs*."""
    report = lineage_report(pairs, required=required)
    if report.errors:
        raise ValueError("Invalid metric lineage:\n  - " + "\n  - ".join(report.errors))


def lineage_required(project_root: Path) -> bool:
    """Whether the project's ``detectkit_project.yml`` sets ``lineage: required``.

    Read leniently and on its own (a missing or unreadable project file means
    "optional"), so metric selection doesn't depend on the rest of the project config.
    """
    import yaml  # noqa: PLC0415

    path = project_root / "detectkit_project.yml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return False
    return isinstance(data, dict) and data.get("lineage") == "required"


# ── relations of one metric ─────────────────────────────────────────────────


def _contains(coarse: dict[str, str], fine: dict[str, str]) -> bool:
    """True when every condition of *coarse* also holds in *fine* (fine is part of coarse)."""
    return all(fine.get(k) == v for k, v in coarse.items())


def structural_relations(name: str, configs: Iterable[MetricConfig]) -> list[dict[str, Any]]:
    """How every other metric in *configs* is related to *name* by declared lineage.

    Each relation is ``{metric, relation, measure, slice?}`` where ``relation`` is one of
    ``total`` (the family's ``{}`` member), ``parent`` (a coarser slice that contains
    this one), ``slice`` (a finer slice inside this one), ``sibling`` (same measure,
    neither contains the other), ``ratio`` (a ratio built on this measure — ``role``
    says numerator or denominator) or ``part`` (for a ratio: a metric of its
    numerator's or denominator's measure).
    """
    configs = list(configs)
    by_name = {c.name: c for c in configs}
    me = by_name.get(name)
    if me is None or me.lineage is None:
        return []
    families = build_families(configs)
    out: list[dict[str, Any]] = []
    lin = me.lineage
    if lin.ratio is not None:
        for role, measure in (
            ("numerator", lin.ratio.numerator),
            ("denominator", lin.ratio.denominator),
        ):
            fam = families.get(measure)
            for other, sl in (fam.members.items() if fam else []):
                out.append(
                    {
                        "metric": other,
                        "relation": "part",
                        "role": role,
                        "measure": measure,
                        "slice": sl,
                    }
                )
        return out
    fam = families[lin.family]
    mine = lin.slice
    for other, sl in fam.members.items():
        if other == name:
            continue
        if not sl:
            relation = "total"
        elif sl != mine and _contains(sl, mine):
            relation = "parent"
        elif sl != mine and _contains(mine, sl):
            relation = "slice"
        else:
            relation = "sibling"
        out.append({"metric": other, "relation": relation, "measure": fam.measure, "slice": sl})
    for other, role in fam.ratios.items():
        out.append({"metric": other, "relation": "ratio", "role": role, "measure": fam.measure})
    return out

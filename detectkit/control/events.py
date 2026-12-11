"""Anomaly events: one product event across metrics, computed on read (RFC 0002 phase 2).

An **episode** is a maximal anomaly streak of one metric (its alert quorum met, one
missing grid point bridged) or a no-data streak. An **event** groups episodes that
overlap in time *and* are related by structure:

- ``lineage``: one family (a total and its slices, siblings) or a ratio and its parts;
- ``same_source``: their SQL reads a common table that isn't a shared dimension.

Overlap alone never merges (the correlation audit: "merge whatever overlaps" fell to
precision 0.18 as the pool grew). Episodes that merely overlap an event are listed on
it as ``also_anomalous``, visible but not merged. Learned co-anomaly links (phase 3)
will add a third kind of edge.

Within a family the **headline** is the highest anomalous node (the total when it is
in the event), and each slice carries its share of the headline's deviation — which
slice the event lives in. Everything is computed from stored detections, like the
alert replay: no state, no writes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import numpy as np

TOLERANCE_POINTS = 2  # grid points of slack when two episodes "overlap"


@dataclass
class Episode:
    metric: str
    kind: str  # "anomaly" | "no_data"
    start: datetime
    end: datetime  # the last point, inclusive
    interval_seconds: int
    points: int
    direction: str | None = None  # "up" | "down" | "mixed"
    deviation: float | None = None  # median (value - center) / |center| over the streak
    abs_deviation: float | None = None  # sum (value - center): the size, in value units
    alerted: bool = False
    open: bool = False  # still running at the window's end

    def overlaps(self, other: Episode) -> bool:
        slack = timedelta(
            seconds=TOLERANCE_POINTS * max(self.interval_seconds, other.interval_seconds)
        )
        return self.start - slack <= other.end and other.start - slack <= self.end


# ── episodes from one metric's rows ─────────────────────────────────────────


def _quorum_ok(records: list[Any], min_detectors: int, direction: str) -> tuple[bool, str | None]:
    """Does this timestamp's set of detection records meet the alert quorum?"""
    hits = [r for r in records if r.is_anomaly]
    if direction in ("up", "down"):
        hits = [r for r in hits if r.direction == direction]
    if direction == "same":
        ups = [r for r in hits if r.direction == "up"]
        downs = [r for r in hits if r.direction == "down"]
        best = ups if len(ups) >= len(downs) else downs
        return len(best) >= min_detectors, (best[0].direction if best else None)
    if len(hits) < min_detectors:
        return False, None
    dirs = {r.direction for r in hits if r.direction in ("up", "down")}
    return True, (dirs.pop() if len(dirs) == 1 else "mixed" if dirs else None)


def _runs(times: list[np.datetime64], step: np.timedelta64) -> list[tuple[int, int]]:
    """Index runs over sorted *times*, bridging one missing grid point."""
    runs: list[tuple[int, int]] = []
    if not times:
        return runs
    start = 0
    for i in range(1, len(times)):
        if times[i] - times[i - 1] > 2 * step:
            runs.append((start, i - 1))
            start = i
    runs.append((start, len(times) - 1))
    return runs


def _to_dt(t: np.datetime64) -> datetime:
    return t.astype("datetime64[ms]").astype(datetime)


def metric_episodes(
    *,
    metric: str,
    interval_seconds: int,
    records: list[Any],
    timestamps: np.ndarray,
    values: np.ndarray,
    min_detectors: int = 1,
    direction: str = "any",
    alert_times: Iterable[datetime],
    window_end: datetime | None,
    quorums: Sequence[tuple[Collection[str] | None, int, str]] | None = None,
) -> list[Episode]:
    """One metric's anomaly and no-data episodes over the loaded window.

    A point is anomalous when **any** of *quorums* holds — one
    ``(detector scope, min_detectors, direction)`` per enabled alerting block, so
    a metric whose second block alerts on a looser rule still gets the episode
    its alert falls in. Without *quorums*, the single ``min_detectors`` /
    ``direction`` rule over every record applies.
    """
    step = np.timedelta64(interval_seconds, "s")
    rules = list(quorums) if quorums else [(None, min_detectors, direction)]
    by_ts: dict[np.datetime64, list[Any]] = {}
    for r in records:
        by_ts.setdefault(r.timestamp, []).append(r)
    hits: list[np.datetime64] = []
    info: dict[np.datetime64, tuple[str | None, float | None, float | None]] = {}
    for ts in sorted(by_ts):
        held: list[Any] | None = None
        d: str | None = None
        for scope, need, way in rules:
            rows = (
                by_ts[ts]
                if scope is None
                else [r for r in by_ts[ts] if getattr(r, "detector_id", None) in scope]
            )
            ok, d = _quorum_ok(rows, need, way)
            if ok:
                held = rows
                break
        if held is None:
            continue
        hits.append(ts)
        rel = absdev = None
        for r in held:
            if r.is_anomaly and r.confidence_lower is not None and r.confidence_upper is not None:
                center = (r.confidence_lower + r.confidence_upper) / 2
                if np.isfinite(r.value):
                    absdev = r.value - center
                    rel = absdev / abs(center) if center else None
                break
        info[ts] = (d, rel, absdev)

    alerts = sorted(np.datetime64(t, "ms") for t in alert_times)
    end_mark = np.datetime64(window_end, "ms") if window_end is not None else None
    out: list[Episode] = []
    for a, b in _runs(hits, step):
        span = hits[a : b + 1]
        dirs = {info[t][0] for t in span if info[t][0] in ("up", "down")}
        rels = [info[t][1] for t in span if info[t][1] is not None]
        abss = [info[t][2] for t in span if info[t][2] is not None]
        out.append(
            Episode(
                metric=metric,
                kind="anomaly",
                start=_to_dt(span[0]),
                end=_to_dt(span[-1]),
                interval_seconds=interval_seconds,
                points=len(span),
                direction=dirs.pop() if len(dirs) == 1 else ("mixed" if dirs else None),
                deviation=float(np.median(rels)) if rels else None,
                abs_deviation=float(np.sum(abss)) if abss else None,
                alerted=bool(
                    any(span[0] <= t <= span[-1] + TOLERANCE_POINTS * step for t in alerts)
                ),
                open=bool(end_mark is not None and span[-1] >= end_mark - step),
            )
        )

    missing = [
        np.datetime64(t, "ms")
        for t, v in zip(timestamps, values, strict=False)
        if v is None or (isinstance(v, float) and not np.isfinite(v))
    ]
    for a, b in _runs(missing, step):
        span = missing[a : b + 1]
        out.append(
            Episode(
                metric=metric,
                kind="no_data",
                start=_to_dt(span[0]),
                end=_to_dt(span[-1]),
                interval_seconds=interval_seconds,
                points=len(span),
                alerted=bool(
                    any(span[0] <= t <= span[-1] + TOLERANCE_POINTS * step for t in alerts)
                ),
                open=bool(end_mark is not None and span[-1] >= end_mark - step),
            )
        )
    return sorted(out, key=lambda e: (e.start, e.metric))


# ── events from everyone's episodes ─────────────────────────────────────────


@dataclass
class Event:
    id: str
    start: datetime
    end: datetime
    open: bool
    headline: str
    members: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    also_anomalous: list[dict[str, Any]] = field(default_factory=list)


class _Union:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, i: int, j: int) -> None:
        self.parent[self.find(i)] = self.find(j)


def _event_id(episodes: list[Episode]) -> str:
    start = min(e.start for e in episodes).isoformat()
    names = ",".join(sorted({e.metric for e in episodes}))
    return hashlib.sha256(f"{start}|{names}".encode()).hexdigest()[:12]


def build_events(
    episodes: list[Episode],
    pairs: dict[frozenset[str], dict[str, Any]],
    roles: dict[str, dict[str, str]],
    totals: set[str],
    same_scope: Callable[[str, str], bool] | None = None,
) -> list[Event]:
    """Group *episodes* into events along structural edges; newest first.

    *pairs* is :func:`~detectkit.control.relations.relation_pairs`; *roles* maps a
    metric to ``{other: relation}`` from its own point of view (``total``, ``slice``,
    ``sibling``, …); *totals* are the metrics that are a family's total.
    *same_scope* (``correlation.scope_tags``) limits the ``also_anomalous``
    neighbours to metrics sharing a scope with a member; ``None`` = one scope.
    """
    n = len(episodes)
    uf = _Union(n)
    edges: list[tuple[int, int, dict[str, Any]]] = []
    for i in range(n):
        for j in range(i + 1, n):
            a, b = episodes[i], episodes[j]
            if a.metric == b.metric or not a.overlaps(b):
                continue
            rel = pairs.get(frozenset({a.metric, b.metric}))
            if rel is None:
                continue
            uf.join(i, j)
            edges.append((i, j, rel))
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)

    events: list[Event] = []
    comp_of = {i: root for root, idx in groups.items() for i in idx}
    for root, idx in groups.items():
        eps = [episodes[i] for i in idx]
        metrics = {e.metric for e in eps}

        def size(e: Episode) -> float:
            return abs(e.deviation) if e.deviation is not None else -1.0

        anomalies = [e for e in eps if e.kind == "anomaly"]
        tops = [e for e in anomalies if e.metric in totals]
        lead = tops or anomalies or eps
        headline = (
            max(lead, key=size).metric
            if tops or anomalies
            else min(eps, key=lambda e: e.start).metric
        )
        head_abs = sum(
            e.abs_deviation or 0.0 for e in eps if e.metric == headline and e.kind == "anomaly"
        )
        members = []
        for e in sorted(eps, key=lambda e: (e.metric != headline, e.start, e.metric)):
            member: dict[str, Any] = {
                "metric": e.metric,
                "role": (
                    "headline"
                    if e.metric == headline
                    else roles.get(headline, {}).get(e.metric)
                    or pairs.get(frozenset({headline, e.metric}), {}).get("reason", "related")
                ),
                "kind": e.kind,
                "start": e.start,
                "end": e.end,
                "points": e.points,
                "direction": e.direction,
                "deviation": e.deviation,
                "alerted": e.alerted,
                "open": e.open,
            }
            if (
                e.metric != headline
                and member["role"] == "slice"
                and head_abs
                and e.abs_deviation is not None
            ):
                member["share_of_headline_deviation"] = e.abs_deviation / head_abs
            members.append(member)
        edge_list = [
            {"a": episodes[i].metric, "b": episodes[j].metric, **rel}
            for i, j, rel in edges
            if comp_of[i] == root
        ]
        seen_edges: set[tuple[str, str]] = set()
        unique_edges = []
        for edge in edge_list:
            key = tuple(sorted((edge["a"], edge["b"])))
            if key not in seen_edges:
                seen_edges.add(key)  # type: ignore[arg-type]
                unique_edges.append(edge)
        start = min(e.start for e in eps)
        end = max(e.end for e in eps)
        neighbours = []
        for k, other in enumerate(episodes):
            if comp_of[k] == root or other.metric in metrics:
                continue
            if any(
                other.overlaps(e) and (same_scope is None or same_scope(e.metric, other.metric))
                for e in eps
            ):
                neighbours.append(
                    {
                        "metric": other.metric,
                        "kind": other.kind,
                        "start": other.start,
                        "end": other.end,
                    }
                )
        events.append(
            Event(
                id=_event_id(eps),
                start=start,
                end=end,
                open=any(e.open for e in eps),
                headline=headline,
                members=members,
                edges=unique_edges,
                also_anomalous=neighbours,
            )
        )
    # fill neighbour event ids once every event exists
    owner: dict[tuple[str, datetime], str] = {}
    for ev in events:
        for m in ev.members:
            owner[(m["metric"], m["start"])] = ev.id
    for ev in events:
        for nb in ev.also_anomalous:
            nb["event"] = owner.get((nb["metric"], nb["start"]))
    events.sort(key=lambda ev: (ev.start, ev.id), reverse=True)
    return events

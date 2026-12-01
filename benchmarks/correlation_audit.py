"""Correlation audit (RFC 0002 phase 0): how should co-breaking metrics become incidents?

``python -m benchmarks.correlation_audit [--seeds 8]``

Each synthetic product (:mod:`benchmarks.correlation_synth`) goes through one
detector recipe (the label-free keyed baseline of the autotune audit, ``hour`` key,
threshold 4) and one alert rule (3 consecutive points; a no-data streak alerts too).
The **alert** is the unit: what a person would get a message for. Grouping methods
then turn the alerts of the evaluation half into incidents:

- ``none``: every alert alone (today);
- ``time``: alerts that overlap in time (± ``TOL`` points) join, whatever they are;
- ``lineage``: only alerts of one family or one source table join (structure, no
  statistics);
- ``learned``: alerts join when they overlap and a co-anomaly link was learned
  between the two metrics on the first half (statistics, no lineage);
- ``lineage+learned``: structure inside families and sources, learned links across
  them, and learned links are never computed inside a family (the RFC's design).

Scores, on the second half:

- pairwise precision / recall / F1 of "these two alerts are one event" against the
  injected events (an alert overlapping no event is noise, alone in the truth);
- messages per event: how many incidents one injected event is split into;
- messages / alerts: how much quieter the channel gets;
- **derived confusion**: the share of learned links that are structural (a total and
  its slice, a ratio and its part), i.e. the false evidence the RFC must prevent;
- cross-measure recall: the share of the true cross-measure activity pairs learned.

Plus the "looks derived" lint on undeclared pairs, by slice share.
"""

from __future__ import annotations

import argparse
import itertools
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from benchmarks.autotune_audit import Rule, keyed_baseline_flags, simulate_alerts
from benchmarks.correlation_synth import ACTIVITY, PER_DAY, Product, build_product
from benchmarks.product_synth import ProductSeries

TOL = 2  # points of slack when two alerts "overlap"
THRESHOLD = 4.0
RULE = Rule(consecutive=3)
SHIFTS = 200
LINK_P = 0.01
LINK_MIN_N = 5
LINK_MIN_LIFT = 2.0
METHODS = ("none", "time", "lineage", "learned", "lineage+learned")


@dataclass(frozen=True)
class Alert:
    metric: str
    onset: int
    end: int  # exclusive
    nodata: bool = False


# ── alerts ───────────────────────────────────────────────────────────────────


def metric_alerts(product: Product) -> dict[str, list[Alert]]:
    out: dict[str, list[Alert]] = {}
    for m in product.metrics:
        series = ProductSeries(
            name=m.name,
            family="correlation",
            step_seconds=600,
            timestamps=product.timestamps,
            values=m.values,
            y_true=np.zeros(product.n, dtype=bool),
            seasonality_data=product.seasonality_data,
            has_rhythm=True,
        )
        finite = m.values[np.isfinite(m.values)]
        kind = "sqrt" if np.median(finite) < 50 else "log"
        flags = keyed_baseline_flags(series, [["hour"]], kind, threshold=THRESHOLD)
        alerts = [Alert(m.name, a.onset, a.end) for a in simulate_alerts(flags, RULE)]
        nan = ~np.isfinite(m.values)
        alerts += [
            Alert(m.name, a.onset, a.end, nodata=True) for a in simulate_alerts(nan, Rule(1))
        ]
        out[m.name] = sorted(alerts, key=lambda a: a.onset)
    return out


def overlaps(a: Alert, b: Alert) -> bool:
    return a.onset - TOL < b.end and b.onset - TOL < a.end


def truth_label(product: Product, alert: Alert) -> int | None:
    """The injected event this alert belongs to, or None (noise)."""
    for ev in product.events:
        if alert.metric in ev.members and alert.onset - TOL < ev.end and ev.start - TOL < alert.end:
            return ev.id
    return None


# ── learned links ────────────────────────────────────────────────────────────


def _cover(alerts: list[Alert], n: int) -> np.ndarray:
    mark = np.zeros(n, dtype=bool)
    for a in alerts:
        mark[max(0, a.onset - TOL) : min(n, a.end + TOL)] = True
    return mark


def _share(a_list: list[Alert], cover_b: np.ndarray) -> float:
    return float(np.mean([cover_b[a.onset : max(a.onset + 1, a.end)].any() for a in a_list]))


def learn_links(
    product: Product, alerts: dict[str, list[Alert]], split: int, *, skip_families: bool
) -> dict[tuple[str, str], tuple[float, float, int]]:
    """Directional co-anomaly links learned on [0, split): (share, lift, n) per kept pair."""
    rng = np.random.default_rng(product.seed + 1000)
    head = {m: [a for a in al if a.end <= split] for m, al in alerts.items()}
    covers = {m: _cover(al, split) for m, al in head.items()}
    links: dict[tuple[str, str], tuple[float, float, int]] = {}
    for a, b in itertools.permutations(head, 2):
        if skip_families and product.structural(a, b):
            continue
        if len(head[a]) < LINK_MIN_N or not head[b]:
            continue
        obs = _share(head[a], covers[b])
        null = np.array(
            [
                _share(head[a], np.roll(covers[b], int(rng.integers(PER_DAY, split - PER_DAY))))
                for _ in range(SHIFTS)
            ]
        )
        p = float((null >= obs).mean())
        lift = obs / max(float(null.mean()), 1e-9)
        if p < LINK_P and lift >= LINK_MIN_LIFT:
            links[(a, b)] = (obs, lift, len(head[a]))
    return links


# ── grouping ─────────────────────────────────────────────────────────────────


class _Union:
    def __init__(self, k: int) -> None:
        self.p = list(range(k))

    def find(self, i: int) -> int:
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def join(self, i: int, j: int) -> None:
        self.p[self.find(i)] = self.find(j)


def group(
    product: Product,
    tail: list[Alert],
    method: str,
    links: dict[tuple[str, str], tuple[float, float, int]],
) -> list[int]:
    """Incident id per alert."""
    uf = _Union(len(tail))
    if method != "none":
        for i, j in itertools.combinations(range(len(tail)), 2):
            a, b = tail[i], tail[j]
            if not overlaps(a, b):
                continue
            ma, mb = product.metric(a.metric), product.metric(b.metric)
            structural = a.metric == b.metric or ma.family == mb.family or ma.source == mb.source
            linked = (a.metric, b.metric) in links or (b.metric, a.metric) in links
            if (
                method == "time"
                or (method == "lineage" and structural)
                or (method == "learned" and (linked or a.metric == b.metric))
                or (method == "lineage+learned" and (structural or linked))
            ):
                uf.join(i, j)
    return [uf.find(i) for i in range(len(tail))]


@dataclass
class Score:
    precision: float
    recall: float
    f1: float
    per_event: float  # incidents per injected event that alerted
    quieter: float  # messages / alerts
    alerts: int
    events: int


def score(product: Product, tail: list[Alert], ids: list[int]) -> Score:
    truth = [truth_label(product, a) for a in tail]
    tp = fp = fn = 0
    for i, j in itertools.combinations(range(len(tail)), 2):
        same_pred = ids[i] == ids[j]
        same_true = truth[i] is not None and truth[i] == truth[j]
        tp += same_pred and same_true
        fp += same_pred and not same_true
        fn += same_true and not same_pred
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    by_event: dict[int, set[int]] = defaultdict(set)
    for t, i in zip(truth, ids, strict=True):
        if t is not None:
            by_event[t].add(i)
    per_event = float(np.mean([len(s) for s in by_event.values()])) if by_event else float("nan")
    return Score(
        precision,
        recall,
        f1,
        per_event,
        len(set(ids)) / max(1, len(tail)),
        len(tail),
        len(by_event),
    )


# ── the "looks derived" lint ─────────────────────────────────────────────────


def hod_residual(values: np.ndarray, hour: np.ndarray) -> np.ndarray:
    """value / median of the same hour over the trailing week − 1."""
    out = np.full(len(values), np.nan)
    for i in range(7 * PER_DAY, len(values)):
        lo = i - 7 * PER_DAY
        same = values[lo:i][hour[lo:i] == hour[i]]
        same = same[np.isfinite(same)]
        if same.size >= 3 and np.median(same) > 0 and np.isfinite(values[i]):
            out[i] = values[i] / np.median(same) - 1
    return out


def lint_pairs(product: Product) -> list[dict]:
    """For every unordered pair: residual correlation, containment, and the verdict."""
    resid = {m.name: hod_residual(m.values, product.hour) for m in product.metrics}
    rows = []
    for ma, mb in itertools.combinations(product.metrics, 2):
        x, y = resid[ma.name], resid[mb.name]
        ok = np.isfinite(x) & np.isfinite(y)
        rc = float(np.corrcoef(x[ok], y[ok])[0, 1]) if ok.sum() > 100 else float("nan")
        va, vb = ma.values, mb.values
        both = np.isfinite(va) & np.isfinite(vb) & (va > 0) & (vb > 0)
        small, big = (va, vb) if np.nanmedian(va) <= np.nanmedian(vb) else (vb, va)
        contained = float(np.mean(small[both] <= big[both])) if both.any() else 0.0
        share = small[both] / big[both]
        stable = float(np.median(np.abs(share - np.median(share))) / max(np.median(share), 1e-9))
        flagged = rc >= 0.95 or (contained >= 0.99 and stable <= 0.05)
        child = ma if ma.share is not None else mb if mb.share is not None else None
        rows.append(
            {
                "a": ma.name,
                "b": mb.name,
                "structural": product.structural(ma.name, mb.name),
                "slice_total": child is not None
                and {ma.name, mb.name} == {child.name, child.measure},
                "share": child.share if child is not None else None,
                "resid_corr": rc,
                "flagged": flagged,
            }
        )
    return rows


# ── the run ──────────────────────────────────────────────────────────────────


def run(seeds: list[int], extra: int = 0, train_weeks: int = 4) -> dict:
    scores: dict[str, list[Score]] = defaultdict(list)
    confusion: dict[str, list[tuple[int, int]]] = defaultdict(list)
    cross_found: dict[str, list[float]] = defaultdict(list)
    lint_rows: list[dict] = []
    activity_measures = {"sessions", "purchases", "rooms", "rounds", "registrations"}
    for seed in seeds:
        product = build_product(seed, extra=extra)
        alerts = metric_alerts(product)
        split = product.n // 2
        train_end = min(split, train_weeks * 7 * PER_DAY)  # the first week is detector warm-up
        tail = sorted(
            (a for al in alerts.values() for a in al if a.onset >= split), key=lambda a: a.onset
        )
        learned = {
            "learned": learn_links(product, alerts, train_end, skip_families=False),
            "lineage+learned": learn_links(product, alerts, train_end, skip_families=True),
        }
        for method in METHODS:
            links = learned.get(method, {})
            scores[method].append(score(product, tail, group(product, tail, method, links)))
        for method, links in learned.items():
            pairs = {tuple(sorted(k)) for k in links}
            structural = sum(product.structural(a, b) for a, b in pairs)
            confusion[method].append((structural, len(pairs)))
            fams = {product.metric(a).family for a in ACTIVITY}
            true_cross = {
                (x, y) for x, y in itertools.combinations(sorted(fams & activity_measures), 2)
            }
            found = {
                tuple(sorted((product.metric(a).family, product.metric(b).family)))
                for a, b in pairs
                if not product.structural(a, b)
            }
            cross_found[method].append(len(true_cross & found) / len(true_cross))
        lint_rows += lint_pairs(product)
    return {"scores": scores, "confusion": confusion, "cross": cross_found, "lint": lint_rows}


def _mean(xs: list[float]) -> float:
    xs = [x for x in xs if x == x]
    return float(np.mean(xs)) if xs else float("nan")


def report(
    res: dict, seeds: list[int], extra: int = 0, lint: bool = True, train_weeks: int = 4
) -> str:
    out = [
        f"{len(seeds)} products × {13 + extra} metrics, 8 weeks at 10 min; links learned on the"
        f" first {train_weeks} weeks (week 1 is detector warm-up), alerts grouped and scored on"
        " the last 4\n"
    ]
    out.append(
        "| method | pair precision | pair recall | pair F1 | incidents per event | messages / alerts | derived confusion | cross-measure links found |"
    )
    out.append("|---|---|---|---|---|---|---|---|")
    for method in METHODS:
        s = res["scores"][method]
        conf = res["confusion"].get(method)
        conf_txt = "—"
        if conf:
            st, tot = sum(c[0] for c in conf), sum(c[1] for c in conf)
            conf_txt = f"{st}/{tot} = {st / tot:.0%}" if tot else "0/0"
        cross = res["cross"].get(method)
        cross_txt = f"{_mean(cross):.0%}" if cross else "—"
        out.append(
            f"| `{method}` | {_mean([x.precision for x in s]):.2f} | {_mean([x.recall for x in s]):.2f} "
            f"| {_mean([x.f1 for x in s]):.2f} | {_mean([x.per_event for x in s]):.2f} "
            f"| {_mean([x.quieter for x in s]):.2f} | {conf_txt} | {cross_txt} |"
        )
    alerts = sum(x.alerts for x in res["scores"]["none"])
    events = sum(x.events for x in res["scores"]["none"])
    out.append(
        f"\n{alerts} alerts from {events} injected events that alerted, in the scored halves.\n"
    )
    if not lint:
        return "\n".join(out)
    out.append(
        '"Looks derived" lint (residual corr ≥ 0.95, or contained ≥ 99 % with a stable share):\n'
    )
    out.append("| pair kind | slice share | flagged | median residual corr |")
    out.append("|---|---|---|---|")
    groups: dict[tuple[str, object], list[dict]] = defaultdict(list)
    for r in res["lint"]:
        if r["slice_total"]:
            key = ("slice ↔ its total", r["share"])
        elif r["structural"]:
            key = ("other structural (siblings, ratio)", "—")
        else:
            key = ("not structural", "—")
        groups[key].append(r)
    for key in sorted(groups, key=lambda k: (k[0], -(k[1] if isinstance(k[1], float) else 9))):
        rows = groups[key]
        flagged = sum(r["flagged"] for r in rows)
        rc = _mean([r["resid_corr"] for r in rows])
        share = f"{key[1]:.2f}" if isinstance(key[1], float) else key[1]
        out.append(f"| {key[0]} | {share} | {flagged}/{len(rows)} | {rc:.2f} |")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seeds", type=int, default=8)
    ap.add_argument(
        "--extra",
        type=int,
        nargs="*",
        default=[0, 30],
        help="pool growth: independent metrics added",
    )
    ap.add_argument(
        "--cold-weeks",
        type=int,
        default=2,
        help="also learn links on only this many weeks (0: skip)",
    )
    args = ap.parse_args(argv)
    seeds = list(range(1, args.seeds + 1))
    for i, extra in enumerate(args.extra):
        print(report(run(seeds, extra), seeds, extra, lint=i == 0))
        print()
    if args.cold_weeks:
        print("Cold start: the same pool, links learned on little history\n")
        res = run(seeds, args.extra[0], train_weeks=args.cold_weeks)
        print(report(res, seeds, args.extra[0], lint=False, train_weeks=args.cold_weeks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

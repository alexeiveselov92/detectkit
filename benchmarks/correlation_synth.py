"""A synthetic product for the correlation audit (RFC 0002 phase 0).

One "product" is a pool of ten-minute metrics with known structure and known events,
shaped like Case C-003 plus what automatic onboarding adds:

- **families**: a measure plus its partition slices of unequal shares, the total being
  the exact sum of its slices (sessions by two regions; purchases by three providers);
- **a ratio** built from the sessions total and a denominator outside the pool;
- **cross-measure activity metrics** (rooms, rounds, registrations) driven by the same
  latent activity factor as the families, each with its own noise;
- **independent metrics** (moderation, translations) with their own rhythm;
- **shared sources**: rooms and rounds read one source table, so its outage takes both
  to no-data at once.

Events are the ground truth. Each one is injected into a known set of metrics:

- ``activity``: the latent activity drops, so every activity metric moves (the C-003
  shape: different measures break together);
- ``slice``: one region slice drops, and its total with it, by its share;
- ``provider``: one purchase provider goes (almost) dark, and the total with it;
- ``single``: one independent metric moves alone, at a random time that may overlap
  other events (two unrelated things can happen at once);
- ``source``: one source table stops delivering, so its metrics go no-data together;
- ``local``: background life — every non-derived metric has its own short ups and
  downs at random times (a slice's carry into its total), about two a week each. They
  are real single-metric events, and they are what makes "merge whatever overlaps"
  fail as the pool grows.

``extra`` adds that many independent metrics (own rhythm, own source, own local
events) to grow the pool the way automatic onboarding would.

Everything is deterministic in ``seed``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from benchmarks.product_synth import _grid, _rhythm, _season_keys

STEP = 600
PER_HOUR = 3600 // STEP
PER_DAY = 24 * PER_HOUR
WEEKS = 8
LOCAL_PER_WEEK = 2


@dataclass
class Metric:
    name: str
    values: np.ndarray  # float64, NaN = no data
    source: str  # the source table its SQL reads
    measure: str | None = None  # lineage: what is counted
    slice: dict[str, str] = field(default_factory=dict)  # lineage: the part of the measure
    ratio: tuple[str, str] | None = None  # lineage: (numerator, denominator) measures
    share: float | None = None  # a slice's mean share of its total (ground truth)

    @property
    def family(self) -> str:
        """The family key: the measure, or the numerator measure for a ratio."""
        if self.ratio is not None:
            return self.ratio[0]
        return self.measure or self.name


@dataclass
class Event:
    id: int
    kind: str  # activity | slice | provider | single | source
    start: int
    end: int  # exclusive
    members: frozenset[str]  # the metrics the event was injected into


@dataclass
class Product:
    seed: int
    timestamps: np.ndarray
    hour: np.ndarray
    dow: np.ndarray
    seasonality_data: np.ndarray
    metrics: list[Metric]
    events: list[Event]

    @property
    def n(self) -> int:
        return len(self.timestamps)

    def metric(self, name: str) -> Metric:
        return next(m for m in self.metrics if m.name == name)

    def structural(self, a: str, b: str) -> bool:
        """True when a and b are related by construction: one family or one ratio."""
        return self.metric(a).family == self.metric(b).family


ACTIVITY = (
    "sessions",
    "sessions__big",
    "sessions__small",
    "purchases",
    "purchases__a",
    "purchases__b",
    "purchases__c",
    "rooms",
    "rounds",
    "registrations",
)


def _ar1(rng: np.random.Generator, n: int, phi: float, sd: float) -> np.ndarray:
    eps = rng.normal(0.0, sd, n)
    out = np.empty(n)
    acc = 0.0
    for i in range(n):
        acc = phi * acc + eps[i]
        out[i] = acc
    return out


def _spans(
    rng: np.random.Generator,
    n: int,
    taken: list[tuple[int, int]],
    count: int,
    hours: tuple[int, int],
    *,
    gap_hours: int = 8,
    exclusive: bool = True,
) -> list[tuple[int, int]]:
    """Spans after a week of warm-up, ``gap_hours`` apart from ``taken`` when exclusive."""
    out: list[tuple[int, int]] = []
    gap = gap_hours * PER_HOUR
    for _ in range(count * 200):
        if len(out) == count:
            break
        length = int(rng.integers(hours[0] * PER_HOUR, hours[1] * PER_HOUR + 1))
        start = int(rng.integers(7 * PER_DAY, n - length - PER_HOUR))
        end = start + length
        pool = taken + out if exclusive else out
        if any(not (end + gap <= s or start >= e + gap) for s, e in pool):
            continue
        out.append((start, end))
    return out


def build_product(seed: int, weeks: int = WEEKS, extra: int = 0) -> Product:
    rng = np.random.default_rng(seed)
    ts = _grid(weeks, STEP)
    n = len(ts)
    hour, dow, season = _season_keys(ts)
    days = np.arange(n) / PER_DAY

    activity = _rhythm(hour, dow, ts, weekend=0.85) * (1 + 0.004 * days)
    activity = activity * np.exp(_ar1(rng, n, 0.995, 0.004))
    other = _rhythm((hour + 3) % 24, dow, ts, weekend=1.1) * np.exp(_ar1(rng, n, 0.995, 0.004))

    act = np.ones(n)  # activity multiplier from activity events
    big = np.ones(n)
    small = np.ones(n)
    prov = {p: np.ones(n) for p in "abc"}
    mod = np.ones(n)
    trans = np.ones(n)
    dark: dict[str, list[tuple[int, int]]] = {"rooms_tbl": [], "users_tbl": []}

    events: list[Event] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, spans: list[tuple[int, int]], members: frozenset[str]) -> None:
        for s, e in spans:
            events.append(Event(len(events), kind, s, e, members))
            taken.append((s, e))

    sp = _spans(rng, n, taken, 2 * weeks, (1, 3))
    for s, e in sp:
        act[s:e] *= rng.uniform(0.35, 0.6)
    add("activity", sp, frozenset(ACTIVITY))

    for which, arr, members in (
        ("big", big, frozenset({"sessions__big", "sessions"})),
        ("small", small, frozenset({"sessions__small", "sessions"})),
    ):
        sp = _spans(rng, n, taken, 3, (1, 3))
        for s, e in sp:
            arr[s:e] *= rng.uniform(0.3, 0.55)
        add("slice", sp, members)
        _ = which

    for p in "abc":
        sp = _spans(rng, n, taken, 2, (2, 4))
        for s, e in sp:
            prov[p][s:e] *= rng.uniform(0.0, 0.1)
        add("provider", sp, frozenset({f"purchases__{p}", "purchases"}))

    # independent things happen whenever they happen: not kept apart from other events
    for name, arr, lo, hi in (("moderation", mod, 1.8, 2.6), ("translations", trans, 0.35, 0.55)):
        sp = _spans(rng, n, [], 4, (1, 3), exclusive=False)
        for s, e in sp:
            arr[s:e] *= rng.uniform(lo, hi)
        add("single", sp, frozenset({name}))

    sp = _spans(rng, n, taken, 2, (1, 2))
    dark["rooms_tbl"].extend(sp)
    add("source", sp, frozenset({"rooms", "rounds"}))

    # background life: independent local ups and downs, anywhere
    local = {
        name: np.ones(n)
        for name in (
            "sessions__big",
            "sessions__small",
            "purchases__a",
            "purchases__b",
            "purchases__c",
            "rooms",
            "rounds",
            "registrations",
            "moderation",
            "translations",
        )
    }
    local.update({f"extra_{k:02d}": np.ones(n) for k in range(extra)})
    for name, arr in local.items():
        sp = _spans(rng, n, [], LOCAL_PER_WEEK * weeks, (1, 2), gap_hours=12, exclusive=False)
        for s, e in sp:
            arr[s:e] *= rng.choice([rng.uniform(0.3, 0.55), rng.uniform(1.8, 2.6)])
        members = {name}
        if "__" in name:
            members.add(name.split("__")[0])  # a slice's move is its total's too
        add("local", sp, frozenset(members))

    def counts(lam: np.ndarray, noise: float = 0.02) -> np.ndarray:
        lam = np.clip(lam * np.exp(rng.normal(0.0, noise, n)), 0.0, None)
        return rng.poisson(lam).astype(float)

    a = activity * act
    share_big = 0.88 + 0.03 * np.sin(2 * np.pi * (hour - 6) / 24)
    sess_big = counts(3000 * a * share_big * big * local["sessions__big"])
    sess_small = counts(3000 * a * (1 - share_big) * small * local["sessions__small"])
    sessions = sess_big + sess_small
    users = counts(0.55 * 3000 * a * (share_big * big + (1 - share_big) * small))
    shares = {"a": 0.6, "b": 0.3, "c": 0.1}
    pur = {p: counts(150 * a * shares[p] * prov[p] * local[f"purchases__{p}"]) for p in "abc"}
    purchases = pur["a"] + pur["b"] + pur["c"]
    rooms = counts(1500 * a * local["rooms"])
    rounds = counts(2500 * a * local["rounds"])
    registrations = counts(150 * a * local["registrations"])
    moderation = counts(200 * other * mod * local["moderation"])
    translations = counts(800 * other * trans * local["translations"])
    extras = []
    for k in range(extra):
        phase = int(rng.integers(0, 24))
        own = _rhythm((hour + phase) % 24, dow, ts, weekend=float(rng.uniform(0.7, 1.2)))
        own = own * np.exp(_ar1(rng, n, 0.995, 0.004))
        name = f"extra_{k:02d}"
        base = float(rng.choice([300.0, 1000.0, 4000.0]))
        extras.append(Metric(name, counts(base * own * local[name]), f"{name}_tbl", measure=name))
    for s, e in dark["rooms_tbl"]:
        rooms[s:e] = np.nan
        rounds[s:e] = np.nan
    with np.errstate(divide="ignore", invalid="ignore"):
        per_user = np.where(users > 0, sessions / users, np.nan)

    metrics = [
        Metric("sessions", sessions, "sessions_tbl", measure="sessions"),
        Metric(
            "sessions__big", sess_big, "sessions_tbl", "sessions", {"region": "big"}, share=0.88
        ),
        Metric(
            "sessions__small",
            sess_small,
            "sessions_tbl",
            "sessions",
            {"region": "small"},
            share=0.12,
        ),
        Metric("purchases", purchases, "purchases_tbl", measure="purchases"),
        *[
            Metric(
                f"purchases__{p}",
                pur[p],
                "purchases_tbl",
                "purchases",
                {"provider": p},
                share=shares[p],
            )
            for p in "abc"
        ],
        Metric("rooms", rooms, "rooms_tbl", measure="rooms"),
        Metric("rounds", rounds, "rooms_tbl", measure="rounds"),
        Metric("registrations", registrations, "users_tbl", measure="registrations"),
        Metric("moderation", moderation, "mod_tbl", measure="moderation"),
        Metric("translations", translations, "chat_tbl", measure="translations"),
        Metric("sessions_per_user", per_user, "sessions_tbl", ratio=("sessions", "users")),
        *extras,
    ]
    events.sort(key=lambda ev: ev.start)
    for i, ev in enumerate(events):
        ev.id = i
    return Product(seed, ts, hour, dow, season, metrics, events)

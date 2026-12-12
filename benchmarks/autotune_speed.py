"""Autotune speed by candidate kind (dev tooling, not in the wheel).

Runs ``dtk autotune``'s engine on the synthetic 10-minute series of
``detect_speed.py`` (two months, a daily and weekly rhythm, spikes, gaps) and
times every detector the search evaluates, grouped by kind:

- ``search``: twelve injected spikes are the labels, so the grid search runs;
- ``profile``: no labels, the label-free ``profile`` engine.

Compare two checkouts by pointing ``PYTHONPATH`` at each::

    PYTHONPATH=. python benchmarks/autotune_speed.py search
"""

from __future__ import annotations

import argparse
import logging
import time
from collections import defaultdict

import numpy as np

from benchmarks.detect_speed import make_series
from detectkit.autotune.labels import IncidentLabels, parse_incident_labels
from detectkit.autotune.runner import autotune_from_data
from detectkit.config.metric_config import AutoTuneConfig
from detectkit.detectors.statistical._windowed import WindowedStatDetector
from detectkit.detectors.statistical.autoreg import AutoregDetector

TIMINGS: list[tuple[tuple, float]] = []


def _timed(cls: type) -> None:
    original = cls.detect

    def detect(self, data):  # type: ignore[no-untyped-def]
        t0 = time.perf_counter()
        results = original(self, data)
        p = self.params
        kind = (
            type(self).__name__,
            p.get("stabilization") or "-",
            p.get("seasonality_mode") or "-",
            "weights" if p.get("window_weights") else "-",
        )
        TIMINGS.append((kind, time.perf_counter() - t0))
        return results

    cls.detect = detect  # type: ignore[method-assign]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("engine", choices=["search", "profile"])
    args = parser.parse_args()
    logging.disable(logging.WARNING)
    _timed(WindowedStatDetector)
    _timed(AutoregDetector)

    data = make_series(60 * 144)
    labels = IncidentLabels([], [])
    if args.engine == "search":
        rng = np.random.default_rng(1)
        finite = np.flatnonzero(np.isfinite(data["value"]))
        picks = rng.choice(finite[200:], 12, replace=False)
        data["value"][picks] *= 4
        stamps = [
            str(data["timestamp"][p].astype("datetime64[s]")).replace("T", " ") for p in picks
        ]
        labels = parse_incident_labels([{"at": s} for s in stamps], interval_seconds=600)

    t0 = time.perf_counter()
    result = autotune_from_data(
        metric_name="synthetic",
        data=data,
        labels=labels,
        interval_seconds=600,
        autotune_cfg=AutoTuneConfig(),
    )
    total = time.perf_counter() - t0
    print(
        f"{args.engine}: {total:.1f} s, winner {result.chosen_detector_type} "
        f"{result.winning_detector_id[:12]} score {result.score!r}"
    )
    by_kind: dict[tuple, list[float]] = defaultdict(list)
    for kind, seconds in TIMINGS:
        by_kind[kind].append(seconds)
    for kind, times in sorted(by_kind.items(), key=lambda kv: -sum(kv[1])):
        print(f"  {' / '.join(kind):45s} {len(times):3d} runs {sum(times):6.1f} s")


if __name__ == "__main__":
    main()

"""Detection speed on production-shaped workloads (dev tooling, not in the wheel).

Times the detect step the way ``dtk run`` drives it — each batch loads the
detector's context window before the points it scores, then keeps only the
scored points — on a synthetic 10-minute series with a daily and weekly rhythm,
spikes and a few gaps:

- **incremental**: one scheduled run (one new point after a full context);
- **backfill**: one month of history in the default 1000-point batches.

Compare two checkouts by pointing ``PYTHONPATH`` at each::

    PYTHONPATH=. python benchmarks/detect_speed.py
    PYTHONPATH=/path/to/old/checkout python benchmarks/detect_speed.py --old

``--old`` drops ``score_from`` (which older versions ignore anyway) so both runs
do the same work as their own ``dtk run``. ``DTK_DETECT_LOOP=1`` forces the
per-point reference loop on new versions.
"""

from __future__ import annotations

import argparse
import json
import logging
import time

import numpy as np

from detectkit.detectors.factory import DetectorFactory

CONFIGS: dict[str, tuple[str, dict]] = {
    # Hand-tuned production shape: a month-long window, recency weighting, hourly key.
    "mad_month_exp_hour": (
        "mad",
        {
            "window_size": 4320,
            "window_weights": "exponential",
            "half_life": 1440,
            "seasonality_components": [["hour"]],
        },
    ),
    "mad_month_hour": ("mad", {"window_size": 4428, "seasonality_components": [["hour"]]}),
    "zscore_week_detrend": (
        "zscore",
        {"window_size": 1008, "detrend": "linear", "window_weights": "exponential"},
    ),
    "iqr_day": ("iqr", {"window_size": 144}),
    "mad_week_clamp": ("mad", {"window_size": 1008, "stabilization": "clamp"}),
    # autoreg defaults (clamp on), and the larger window autotune searches.
    "autoreg_default": ("autoreg", {}),
    "autoreg_week": ("autoreg", {"window_size": 1008, "lags": 8, "min_samples": 252}),
    # What the `profile` autotune engine emits for a seasonal metric.
    "profile_baseline_clamp": (
        "mad",
        {
            "window_size": 1008,
            "seasonality_components": [["hour", "dow"]],
            "seasonality_mode": "baseline",
            "seasonality_lookback": 8064,
            "stabilization": "clamp",
            "transform": "log",
            "min_samples_per_group": 4,
        },
    ),
}


def make_series(n: int, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    idx = np.arange(n)
    hour = (idx // 6) % 24
    dow = (idx // 144) % 7
    base = 1000 * (1 + 0.5 * np.sin(2 * np.pi * hour / 24)) * (1 + 0.2 * (dow >= 5))
    value = rng.poisson(base).astype(float)
    value[rng.choice(n, n // 600, replace=False)] *= 3
    for start in rng.choice(n - 50, n // 2500, replace=False):
        value[start : start + int(rng.integers(1, 40))] = np.nan
    payload = [json.dumps({"hour": int(h), "dow": int(d)}) for h, d in zip(hour, dow, strict=True)]
    return {
        "timestamp": np.datetime64("2026-01-01T00:00") + idx * np.timedelta64(10, "m"),
        "value": value,
        "seasonality_data": np.array(payload, dtype=object),
        "seasonality_columns": ["hour", "dow"],
    }


def run_batch(detector, data: dict, start: int, stop: int, old: bool) -> int:
    """One detect-step batch: the context window, then points [start, stop)."""
    lo = max(0, start - detector.get_context_size())
    batch = {k: (v[lo:stop] if isinstance(v, np.ndarray) else v) for k, v in data.items()}
    if not old:
        batch["score_from"] = data["timestamp"][start]
    first = data["timestamp"][start]
    kept = [r for r in detector.detect(batch) if np.datetime64(r.timestamp, "ms") >= first]
    return len(kept)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--old", action="store_true", help="checkout predates score_from")
    parser.add_argument("--configs", nargs="*", default=list(CONFIGS))
    args = parser.parse_args()
    logging.disable(logging.WARNING)  # seasonality under-fill notices

    month = 30 * 144
    print(f"{'config':24s} {'context':>8s} {'incremental run':>16s} {'backfill 1 month':>17s}")
    for name in args.configs:
        detector_type, params = CONFIGS[name]
        detector = DetectorFactory.create(detector_type, params)
        context = detector.get_context_size()
        data = make_series(context + month + 3)
        end = context + month

        t0 = time.perf_counter()
        for k in range(3):
            run_batch(detector, data, end + k, end + k + 1, args.old)
        incremental = (time.perf_counter() - t0) / 3

        t0 = time.perf_counter()
        start = context
        while start < end:
            run_batch(detector, data, start, min(end, start + 1000), args.old)
            start += 1000
        backfill = time.perf_counter() - t0
        print(
            f"{name:24s} {context:8d} {incremental * 1000:13.0f} ms {backfill:16.1f}s", flush=True
        )


if __name__ == "__main__":
    main()

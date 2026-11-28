"""``seasonality_mode: baseline`` for the windowed detectors, plus ``transform``.

The default ``multiplier`` mode corrects one trailing window's statistics with
per-group multipliers, so a single ``window_size`` has to be short enough for a
fresh level and long enough for every seasonal group to fill — and separate
groups correct each other poorly on a strong multiplicative rhythm (measured in
``benchmarks/README.md``, "Autotune audit"; RFC 0003).

``baseline`` decouples the two. Each point, as it is processed, is reduced to a
fixed **residual**:

    residual = z − level − Σ offset_c

- ``z`` is the processed value, optionally transformed (``log`` / ``sqrt``) so a
  multiplicative rhythm becomes additive;
- ``level`` is the median of the ``window_size`` (stabilized) points before it —
  seasonal-neutral when the window spans whole cycles (a week, typically);
- ``offset_c`` is component *c*'s profile at the point's key combination: the
  median of the matching residual (before component *c*) of past points with the
  same key, within ``seasonality_lookback`` points. Fewer than
  ``min_samples_per_group`` such points → no offset (the coarser model stands).

A point's band is ``level + Σ offset_c`` plus the subclass's interval over the
window of residuals (the same ``_compute_stats`` / ``_build_interval`` hooks, the
same weighting and detrending), mapped back to the original units. Residuals are
fixed once computed — later clamps never rewrite them — so an incremental run
with :meth:`get_context_size` history reproduces a continuous one.
"""

from __future__ import annotations

from typing import Any

import numpy as np

TRANSFORMS = {None, "log", "sqrt"}
SEASONALITY_MODES = {"multiplier", "baseline"}


def apply_transform(values: np.ndarray, transform: str | None) -> np.ndarray:
    """Variance-stabilizing transform; values outside its domain become NaN."""
    if transform is None:
        return values
    x = np.asarray(values, dtype=float)
    with np.errstate(invalid="ignore"):
        if transform == "log":  # log(1 + x), x >= 0
            return np.where(x >= 0, np.log1p(np.where(x >= 0, x, 0.0)), np.nan)
        # Anscombe: Poisson counts → ~unit variance
        return np.where(x >= -0.375, 2.0 * np.sqrt(np.where(x >= -0.375, x, 0.0) + 0.375), np.nan)


def invert_transform(z: float, transform: str | None) -> float:
    if transform is None:
        return z
    if transform == "log":
        return float(np.expm1(z))
    return float(max(z, 0.0) / 2.0) ** 2 - 0.375


def combo_codes(
    seasonality_dict: dict[str, np.ndarray], cols: list[str], n: int
) -> tuple[np.ndarray, int]:
    """Integer code per point for the key combination of *cols* (-1: a key is missing)."""
    present = [c for c in cols if c in seasonality_dict]
    codes = np.full(n, -1, dtype=np.int64)
    if len(present) != len(cols):
        return codes, 0
    mapping: dict[tuple, int] = {}
    arrays = [seasonality_dict[c] for c in cols]
    for i in range(n):
        key = tuple(a[i] for a in arrays)
        if any(k is None for k in key):
            continue
        codes[i] = mapping.setdefault(key, len(mapping))
    return codes, len(mapping)


class ComboIndex:
    """Past points sharing a key combination, within a lookback, in O(log n)."""

    def __init__(self, codes: np.ndarray) -> None:
        self.codes = codes
        self.by_code: dict[int, np.ndarray] = {}
        valid = np.flatnonzero(codes >= 0)
        if valid.size:
            order = valid[np.argsort(codes[valid], kind="mergesort")]
            bounds = np.flatnonzero(np.diff(codes[order])) + 1
            for chunk in np.split(order, bounds):
                self.by_code[int(codes[chunk[0]])] = np.sort(chunk)

    def past(self, i: int, lookback: int) -> np.ndarray:
        code = int(self.codes[i])
        if code < 0:
            return np.empty(0, dtype=np.int64)
        idx = self.by_code[code]
        lo = np.searchsorted(idx, i - lookback, side="left")
        hi = np.searchsorted(idx, i, side="left")
        return idx[lo:hi]


def _record(
    resid: list[np.ndarray], i: int, z_value: float, level: float, offsets: list[float]
) -> None:
    """Fix point *i*'s residual chain (before each component, then final)."""
    dev = z_value - level
    for c, off in enumerate(offsets):
        resid[c][i] = dev
        dev -= off
    resid[len(offsets)][i] = dev


class BaselineSeasonalityMixin:
    """The ``baseline`` detection loop; mixed into ``WindowedStatDetector``."""

    params: dict[str, Any]

    def _lookback_points(self) -> int:
        lookback = self.params.get("seasonality_lookback")
        return int(lookback) if lookback is not None else 4 * int(self.params["window_size"])

    def _detect_baseline(
        self,
        *,
        timestamps: np.ndarray,
        values: np.ndarray,
        processed_values: np.ndarray,
        smoothed_values: np.ndarray,
        seasonality_dict: dict[str, np.ndarray],
        weight_lut: np.ndarray | None,
    ) -> list[Any]:
        from detectkit.detectors.base import DetectionResult  # noqa: PLC0415
        from detectkit.utils.stats import effective_sample_size  # noqa: PLC0415

        p = self.params
        threshold = p["threshold"]
        window_size = int(p["window_size"])
        min_samples = int(p["min_samples"])
        min_per_group = int(p["min_samples_per_group"])
        transform = p.get("transform")
        stabilization = p.get("stabilization")
        detrend = p.get("detrend")
        weighted = p.get("window_weights") is not None
        lookback = self._lookback_points()

        n = len(timestamps)
        z = apply_transform(processed_values, transform)
        work = z.copy()
        comps = [[g] if isinstance(g, str) else list(g) for g in p["seasonality_components"]]
        indexes = [ComboIndex(combo_codes(seasonality_dict, cols, n)[0]) for cols in comps]
        n_comp = len(comps)
        # resid[c][j]: point j's residual before component c (c = n_comp: final)
        resid = [np.full(n, np.nan) for _ in range(n_comp + 1)]
        results: list[DetectionResult] = []

        for i in range(n):
            current_val = values[i]
            current_processed = processed_values[i]
            ts = timestamps[i]
            if np.isnan(current_processed) or np.isnan(z[i]):
                reason = "missing_data" if np.isnan(current_processed) else "outside_transform"
                results.append(
                    DetectionResult(
                        timestamp=ts,
                        value=current_val,
                        processed_value=current_processed,
                        is_anomaly=False,
                        detection_metadata={"reason": reason},
                    )
                )
                continue

            start = max(0, i - window_size)
            level_window = work[start:i]
            level_window = level_window[~np.isnan(level_window)]
            if len(level_window) < min_samples:
                results.append(self._insufficient(DetectionResult, ts, current_val, current_processed, len(level_window), min_samples))  # type: ignore[attr-defined]
                continue
            level = float(np.median(level_window))

            offsets: list[float] = []
            profile_meta: list[dict[str, Any]] = []
            for c, index in enumerate(indexes):
                past = index.past(i, lookback)
                vals = resid[c][past]
                vals = vals[~np.isnan(vals)]
                if len(vals) >= min_per_group:
                    offsets.append(float(np.median(vals)))
                    profile_meta.append(
                        {"group": comps[c], "offset": offsets[-1], "samples": int(len(vals))}
                    )
                else:
                    offsets.append(0.0)
                    profile_meta.append(
                        {
                            "group": comps[c],
                            "offset": 0.0,
                            "samples": int(len(vals)),
                            "reason": "insufficient_group_data",
                        }
                    )
            offset = level + sum(offsets)

            window = resid[n_comp][start:i]
            valid_mask = ~np.isnan(window)
            window_valid = window[valid_mask]
            if len(window_valid) < min_samples:
                _record(resid, i, float(z[i]), level, offsets)
                results.append(self._insufficient(DetectionResult, ts, current_val, current_processed, len(window_valid), min_samples))  # type: ignore[attr-defined]
                continue

            ages = np.arange(i - start, 0, -1, dtype=np.int64)[valid_mask]
            weights = self._weights_for(ages, weight_lut)  # type: ignore[attr-defined]
            slope = 0.0
            if detrend == "linear":
                slope = self._estimate_slope(window_valid, ages, weights)  # type: ignore[attr-defined]
            for_stats = window_valid + slope * ages if slope != 0.0 else window_valid
            stats = self._compute_stats(for_stats, weights)  # type: ignore[attr-defined]
            lo_r, hi_r = self._build_interval(stats, threshold)  # type: ignore[attr-defined]
            if lo_r > hi_r:
                lo_r, hi_r = hi_r, lo_r
            lower, upper = offset + lo_r, offset + hi_r

            current_z = float(z[i])
            is_anomaly = current_z < lower or current_z > upper
            if stabilization == "clamp" and is_anomaly:
                work[i] = lower if current_z < lower else upper
            _record(resid, i, float(work[i]), level, offsets)

            metadata: dict[str, Any] = {"seasonality_mode": "baseline", "level": level}
            for name, _kind in self.STATS:  # type: ignore[attr-defined]
                metadata[f"residual_{name}"] = float(stats[name])
            metadata["window_size"] = int(len(window_valid))
            metadata["seasonal_offsets"] = profile_meta
            if transform:
                metadata["transform"] = transform
            if weighted:
                metadata["ess"] = round(effective_sample_size(weights), 1)
            if detrend == "linear":
                metadata["trend_slope_per_point"] = float(slope)
            if p.get("smoothing") or p.get("input_type") != "values":
                metadata["preprocessing"] = {
                    "input_type": p.get("input_type", "values"),
                    "smoothing": p.get("smoothing"),
                }
                if p.get("smoothing"):
                    metadata["preprocessing"]["smoothed_value"] = float(smoothed_values[i])
            if is_anomaly:
                below = current_z < lower
                distance = (lower - current_z) if below else (current_z - upper)
                metadata.update(
                    {
                        "direction": "below" if below else "above",
                        "severity": float(
                            self._severity(current_z - offset, stats, distance)  # type: ignore[attr-defined]
                        ),
                        "distance": float(distance),
                    }
                )

            results.append(
                DetectionResult(
                    timestamp=ts,
                    value=current_val,
                    processed_value=current_processed,
                    is_anomaly=is_anomaly,
                    confidence_lower=invert_transform(lower, transform),
                    confidence_upper=invert_transform(upper, transform),
                    detection_metadata=metadata,
                )
            )
        return results

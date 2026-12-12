"""Batched ``detect()`` for the windowed detectors (multiplier mode).

The per-point loop in ``_windowed.py`` spends most of its time in Python
overhead and in sorting one window at a time. This path lays the trailing
windows of a block of points out as the rows of one ``(k, window_size)``
matrix and computes every row's statistics with the exact row-wise helpers of
``_rowstats.py``, so it returns **the same results as the loop, bit for bit**
(the loop stays as the reference and as the fallback).

- The series is front-padded with ``window_size`` NaNs, so row *i* is always
  ``work[i : i + window_size]`` of the padded array and column *c* has age
  ``window_size - c`` — the same window, ages and weights the loop builds.
- Seasonality groups become integer key codes per point; a row's group members
  are the valid window points whose code equals the current point's — the same
  set ``create_seasonality_mask`` selects with ``==``.
- ``stabilization: clamp`` is sequential (a flagged point changes the windows
  after it). Blocks are computed speculatively from the current history and
  accepted up to and including the first flagged point, whose clamp is then
  written back. Flags cluster, so the points after a clamp are scored one at a
  time by the loop's own step (``_score_point``) until ``_CLAMP_CLEAN_RUN`` in a
  row pass unflagged; blocks then resume and grow. Every accepted row was
  computed from final history, so the result equals the sequential loop.

A detector opts in by implementing ``_compute_stats_rows`` (the batched twin of
``_compute_stats``); a subclass that overrides only ``_compute_stats`` falls
back to the loop automatically.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from detectkit.detectors.base import DetectionResult
from detectkit.detectors.statistical._rowstats import rowwise_ess, rowwise_percentiles

# Matrix elements per block (rows × window_size): bounds the working memory.
_BLOCK_ELEMENTS = 1 << 20
# First block size with stabilization; grows while blocks pass without a flag.
_CLAMP_START_ROWS = 8
# After a clamp, points are scored one at a time (the reference step) until this
# many in a row come out unflagged: flags cluster, and a block computed past a
# flag is thrown away, so batching right after one costs more than it saves.
_CLAMP_CLEAN_RUN = 16


class FastPathUnsupported(Exception):
    """The inputs need the reference loop (raised before any result is built)."""


def key_codes(seasonality_dict: dict[str, np.ndarray], cols: list[str], n: int) -> np.ndarray:
    """Integer code per point such that equal codes ⇔ every column compares ``==``.

    Mirrors ``create_seasonality_mask`` (element-wise ``==`` on the parsed
    arrays, so ``None == None`` matches). Values whose ``==`` isn't an
    equivalence a dict can reproduce (NaN, unhashable) raise
    :class:`FastPathUnsupported`.
    """
    per_col = []
    for col in cols:
        mapping: dict[Any, int] = {}
        arr = seasonality_dict[col]
        codes = np.empty(n, dtype=np.int64)
        for idx in range(n):
            val = arr[idx]
            if isinstance(val, (float, np.floating)) and math.isnan(val):
                raise FastPathUnsupported("NaN seasonality key")
            try:
                codes[idx] = mapping.setdefault(val, len(mapping))
            except TypeError as exc:  # unhashable key
                raise FastPathUnsupported("unhashable seasonality key") from exc
        per_col.append(codes)
    if len(per_col) == 1:
        return per_col[0]
    stacked = np.stack(per_col, axis=1)
    return np.unique(stacked, axis=0, return_inverse=True)[1].reshape(-1).astype(np.int64)


class FastWindowMixin:
    """The batched multiplier-mode pipeline; mixed into ``WindowedStatDetector``."""

    params: dict[str, Any]
    STATS: tuple[tuple[str, str], ...]

    def _compute_stats_rows(
        self, values: np.ndarray, weights: np.ndarray | None, mask: np.ndarray
    ) -> dict[str, np.ndarray]:
        """Batched ``_compute_stats``: one value per row over the masked members.

        *weights* is ``None`` (uniform) or a per-column vector. Must equal
        ``_compute_stats`` on each row's compacted members exactly. Not
        implemented → the detector always uses the per-point loop.
        """
        raise NotImplementedError

    def _batch_supported(self) -> bool:
        """True when the class's batched hook matches its ``_compute_stats``."""
        cls = type(self)

        def owner(name: str) -> type:
            return next(k for k in cls.__mro__ if name in k.__dict__)

        rows_owner = owner("_compute_stats_rows")
        if rows_owner is FastWindowMixin:
            return False
        # A subclass that re-implements _compute_stats without the batched
        # twin would silently score with its parent's statistics.
        return issubclass(rows_owner, owner("_compute_stats"))

    # ------------------------------------------------------------------

    def _rows_slope(
        self, values: np.ndarray, valid: np.ndarray, ages: np.ndarray, weights: np.ndarray | None
    ) -> np.ndarray:
        """Batched ``_estimate_slope`` (split-median) for every row."""
        k, width = values.shape
        count = valid.sum(axis=1)
        first = np.argmax(valid, axis=1)
        last = width - 1 - np.argmax(valid[:, ::-1], axis=1)
        mid = (ages[last] + ages[first]) / 2.0
        old = valid & (ages[None, :] > mid[:, None])
        new = valid & ~old
        ok = (count >= 4) & (old.sum(axis=1) >= 2) & (new.sum(axis=1) >= 2)
        slope = np.zeros(k)
        if not ok.any():
            return slope
        rows = np.flatnonzero(ok)
        v, o, nw = values[rows], old[rows], new[rows]
        age_values = np.broadcast_to(ages.astype(float), v.shape)
        (med_new,) = rowwise_percentiles(v, weights, nw, (50.0,))
        (med_old,) = rowwise_percentiles(v, weights, o, (50.0,))
        (age_new,) = rowwise_percentiles(age_values, weights, nw, (50.0,))
        (age_old,) = rowwise_percentiles(age_values, weights, o, (50.0,))
        with np.errstate(divide="ignore", invalid="ignore"):
            raw = (med_new - med_old) / (age_old - age_new)
        slope[rows] = np.where(age_old == age_new, 0.0, raw)
        return slope

    def _block_stats(
        self,
        windows: np.ndarray,
        ages: np.ndarray,
        weights: np.ndarray | None,
        group_masks: list[np.ndarray | None],
    ) -> dict[str, Any]:
        """Statistics for the scorable rows of one block (all rows are scorable)."""
        valid = ~np.isnan(windows)
        slope = np.zeros(windows.shape[0])
        stats_values = windows
        if self.params.get("detrend") == "linear":
            slope = self._rows_slope(windows, valid, ages, weights)
            shifted = windows + slope[:, None] * ages[None, :]
            stats_values = np.where(slope[:, None] != 0.0, shifted, windows)
        global_stats = self._compute_stats_rows(stats_values, weights, valid)
        groups = []
        mspg = self.params.get("min_samples_per_group")
        for same_key in group_masks:
            combined = valid if same_key is None else valid & same_key
            size = combined.sum(axis=1)
            enough = np.flatnonzero(size >= mspg)
            stats = {}
            if enough.size:
                stats = self._compute_stats_rows(stats_values[enough], weights, combined[enough])
            groups.append((size, enough, stats))
        ess = None
        if self.params.get("window_weights") is not None:
            ess = rowwise_ess(weights, valid)
        return {"slope": slope, "global": global_stats, "groups": groups, "ess": ess}

    def _detect_fast(
        self,
        *,
        timestamps: np.ndarray,
        values: np.ndarray,
        processed_values: np.ndarray,
        smoothed_values: np.ndarray,
        z_values: np.ndarray,
        seasonality_dict: dict[str, np.ndarray],
        weight_lut: np.ndarray | None,
        emit_from: int = 0,
    ) -> list[DetectionResult]:
        p = self.params
        window = int(p["window_size"])
        min_samples = p["min_samples"]
        mspg = p.get("min_samples_per_group")
        clamp = p.get("stabilization") == "clamp"
        stabilized = bool(p.get("stabilization"))
        components = p.get("seasonality_components")
        n = len(timestamps)

        # Group key codes (built first: an unsupported key aborts before any work).
        group_specs: list[tuple[list[str], np.ndarray | None]] = []
        if components and seasonality_dict:
            for group in components:
                cols = [group] if isinstance(group, str) else list(group)
                if not cols or any(c not in seasonality_dict for c in cols):
                    group_specs.append((cols, None))  # mask is all-True
                else:
                    codes = key_codes(seasonality_dict, cols, n)
                    padded = np.concatenate([np.full(window, -1, dtype=np.int64), codes])
                    group_specs.append((cols, padded))

        work = np.concatenate([np.full(window, np.nan), z_values])
        replaced = np.zeros(n, dtype=bool) if stabilized else None
        view = sliding_window_view(work, window)
        code_views = [None if c is None else sliding_window_view(c, window) for _, c in group_specs]
        ages = np.arange(window, 0, -1, dtype=np.int64)
        weights = None if weight_lut is None else weight_lut[ages - 1]

        max_rows = max(8, _BLOCK_ELEMENTS // window)
        block = _CLAMP_START_ROWS if clamp else max_rows
        results: list[DetectionResult] = []
        ctx = None
        if clamp:
            from detectkit.detectors.statistical._windowed import PointContext  # noqa: PLC0415

            ctx = PointContext(
                timestamps=timestamps,
                values=values,
                processed_values=processed_values,
                smoothed_values=smoothed_values,
                z_values=z_values,
                work_values=work[window:],  # a view: the step's clamps land in `work`
                replaced=replaced,
                seasonality_dict=seasonality_dict,
                weight_lut=weight_lut,
            )
        stepping = False  # scoring point by point after a clamp
        clean = 0
        start = emit_from
        while start < n:
            if stepping:
                assert ctx is not None
                result, flagged = self._score_point(start, ctx)  # type: ignore[attr-defined]
                results.append(result)
                start += 1
                clean = 0 if flagged else clean + 1
                if clean >= _CLAMP_CLEAN_RUN:
                    stepping, block = False, _CLAMP_START_ROWS
                continue
            stop = min(n, start + block)
            rows = np.arange(start, stop)
            windows = view[start:stop]
            counts = (~np.isnan(windows)).sum(axis=1)
            current_nan = np.isnan(z_values[start:stop])
            scorable = np.flatnonzero(~current_nan & (counts >= min_samples))
            # The current point's own code sits one past the window: compare to it.
            same_key = [
                (
                    None
                    if cv is None
                    else cv[rows[scorable]] == group_specs[g][1][rows[scorable] + window][:, None]
                )
                for g, cv in enumerate(code_views)
            ]
            stats = None
            if scorable.size:
                stats = self._block_stats(windows[scorable], ages, weights, same_key)
            slot = np.full(stop - start, -1)
            slot[scorable] = np.arange(scorable.size)

            flagged_at = None
            for off in range(stop - start):
                i = start + off
                ts, val, proc = timestamps[i], values[i], processed_values[i]
                if current_nan[off]:
                    results.append(
                        DetectionResult(
                            timestamp=ts,
                            value=val,
                            processed_value=proc,
                            is_anomaly=False,
                            detection_metadata={
                                "reason": "missing_data" if np.isnan(proc) else "outside_transform"
                            },
                        )
                    )
                    continue
                r = int(slot[off])
                if r < 0:
                    results.append(
                        DetectionResult(
                            timestamp=ts,
                            value=val,
                            processed_value=proc,
                            is_anomaly=False,
                            detection_metadata={
                                "reason": "insufficient_data",
                                "window_size": int(counts[off]),
                                "min_samples": min_samples,
                            },
                        )
                    )
                    continue

                assert stats is not None
                global_stats = {name: float(stats["global"][name][r]) for name, _ in self.STATS}
                adjusted_stats = dict(global_stats)
                multipliers_applied: list[dict[str, Any]] = []
                slope = float(stats["slope"][r])
                for (cols, _codes), (size, enough, gstats) in zip(
                    group_specs, stats["groups"], strict=False
                ):
                    group_size = int(size[r])
                    if group_size < mspg:
                        entry: dict[str, Any] = {
                            "group": cols,
                            "reason": "insufficient_group_data",
                            "group_size": group_size,
                        }
                        for name, _ in self.STATS:
                            entry[f"{name}_multiplier"] = 1.0
                        multipliers_applied.append(entry)
                        continue
                    gr = int(np.searchsorted(enough, r))
                    entry = {"group": cols, "group_size": group_size}
                    for name, kind in self.STATS:
                        global_val = global_stats[name]
                        ok = global_val > 0 if kind == "spread" else global_val != 0
                        multiplier = float(gstats[name][gr]) / global_val if ok else 1.0
                        adjusted_stats[name] *= multiplier
                        entry[f"{name}_multiplier"] = float(multiplier)
                    multipliers_applied.append(entry)

                ess = None
                if p.get("window_weights") is not None:
                    ess = round(float(stats["ess"][r]), 1)
                n_replaced = 0
                if replaced is not None:
                    n_replaced = int(np.count_nonzero(replaced[max(0, i - window) : i]))
                current_z = z_values[i]
                result, is_anomaly, lower, upper = self._finish_point(  # type: ignore[attr-defined]
                    timestamp=ts,
                    value=val,
                    processed=proc,
                    current_z=current_z,
                    global_stats=global_stats,
                    adjusted_stats=adjusted_stats,
                    multipliers_applied=multipliers_applied,
                    n_valid=int(counts[off]),
                    ess=ess,
                    slope=slope,
                    n_replaced=n_replaced,
                    smoothed_value=smoothed_values[i],
                )
                results.append(result)
                if clamp and is_anomaly:
                    work[window + i] = lower if current_z < lower else upper
                    replaced[i] = True  # type: ignore[index]
                    flagged_at = off
                    break

            if flagged_at is None:
                start = stop
                if clamp:
                    block = min(max_rows, block * 2)
            else:
                start = start + flagged_at + 1
                stepping, clean = True, 0
        return results

"""Batched ``seasonality_mode: baseline`` (the companion of ``_windowed_fast.py``).

Returns **exactly** what the per-point loop in ``_baseline.py`` returns. Each
point's chain — level (median of the trailing window), one same-key offset per
component, residual, residual-window statistics — only reads points before it,
so a block of points is computed in dependency order instead of point by point:

1. the level of every row (the working history is final before the block);
2. per component *c*, in order: the residual before *c* of every row in the
   block is known (the previous step), so every row's offset — the median of
   that residual over its past same-key points, block rows included — is
   computed at once, then the residual after *c*;
3. the final residuals fill the residual windows, and the subclass statistics
   are computed row-wise (``_compute_stats_rows``).

A row's residual is recorded from its raw value unless it is flagged under
``stabilization: clamp``. As in the windowed path, blocks are speculative under
clamp: accepted up to and including the first flagged row, whose clamped value
and residual chain are written back. The points after it are scored one at a
time by the loop's own step (``_baseline_point``) until ``_CLAMP_CLEAN_RUN`` in a
row pass unflagged, then blocks resume.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from detectkit.detectors.base import DetectionResult
from detectkit.detectors.statistical._baseline import ComboIndex, apply_transform, combo_codes
from detectkit.detectors.statistical._rowstats import compact, count_groups, rowwise_ess

_BLOCK_ELEMENTS = 1 << 20
_CLAMP_START_ROWS = 8
_CLAMP_CLEAN_RUN = 16  # see _windowed_fast: step point by point after a clamp
_SMALL_GROUP = 2


def rowwise_median(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Per-row ``np.median`` of the masked members, in their row order."""
    out = np.full(values.shape[0], np.nan)
    for rows, n in count_groups(mask):
        group = compact(values, mask, rows, n)
        if len(rows) <= _SMALL_GROUP:
            for g, row in enumerate(rows):
                out[row] = float(np.median(group[g]))
        else:
            out[rows] = np.median(group, axis=1)
    return out


class _PastIndex:
    """Every point's past same-key points within a lookback, as a gather matrix."""

    def __init__(self, codes: np.ndarray) -> None:
        index = ComboIndex(codes)
        self.combo = index  # the loop's own index, for the point-by-point steps
        self.codes = codes
        self.flat = np.concatenate(
            [index.by_code[c] for c in sorted(index.by_code)] or [np.empty(0, dtype=np.int64)]
        ).astype(np.int64)
        self.code_start: dict[int, int] = {}
        self.code_idx: dict[int, np.ndarray] = {}
        pos = 0
        for c in sorted(index.by_code):
            self.code_start[c] = pos
            self.code_idx[c] = index.by_code[c]
            pos += len(index.by_code[c])

    def gather(self, rows: np.ndarray, lookback: int, series: np.ndarray) -> np.ndarray:
        """``series`` at each row's past same-key points (NaN-padded, oldest first)."""
        k = len(rows)
        lo = np.zeros(k, dtype=np.int64)
        hi = np.zeros(k, dtype=np.int64)
        row_codes = self.codes[rows]
        for code in np.unique(row_codes):
            if code < 0:
                continue
            sel = row_codes == code
            idx = self.code_idx[int(code)]
            base = self.code_start[int(code)]
            lo[sel] = base + np.searchsorted(idx, rows[sel] - lookback, side="left")
            hi[sel] = base + np.searchsorted(idx, rows[sel], side="left")
        width = int((hi - lo).max()) if k else 0
        if width == 0:
            return np.full((k, 1), np.nan)
        pos = lo[:, None] + np.arange(width)[None, :]
        inside = pos < hi[:, None]
        points = self.flat[np.where(inside, pos, 0)]
        return np.where(inside, series[points], np.nan)


class FastBaselineMixin:
    """The batched baseline pipeline; mixed into ``WindowedStatDetector``."""

    params: dict[str, Any]
    STATS: tuple[tuple[str, str], ...]

    def _detect_baseline_fast(
        self,
        *,
        timestamps: np.ndarray,
        values: np.ndarray,
        processed_values: np.ndarray,
        smoothed_values: np.ndarray,
        seasonality_dict: dict[str, np.ndarray],
        weight_lut: np.ndarray | None,
        emit_from: int = 0,
    ) -> list[DetectionResult]:
        p = self.params
        window = int(p["window_size"])
        min_samples = int(p["min_samples"])
        min_per_group = int(p["min_samples_per_group"])
        clamp = p.get("stabilization") == "clamp"
        lookback = self._lookback_points()  # type: ignore[attr-defined]
        weighted = p.get("window_weights") is not None

        n = len(timestamps)
        z = apply_transform(processed_values, p.get("transform"))
        comps = [[g] if isinstance(g, str) else list(g) for g in p["seasonality_components"]]
        pasts = [_PastIndex(combo_codes(seasonality_dict, cols, n)[0]) for cols in comps]
        n_comp = len(comps)

        # Front-padded history: row i's trailing window is padded[i : i + window].
        work = np.concatenate([np.full(window, np.nan), z])
        resid = np.full((n_comp + 1, window + n), np.nan)
        work_view = sliding_window_view(work, window)
        final_view = sliding_window_view(resid[n_comp], window)
        ages = np.arange(window, 0, -1, dtype=np.int64)
        weights = None if weight_lut is None else weight_lut[ages - 1]
        skip = np.isnan(processed_values) | np.isnan(z)

        max_rows = max(8, _BLOCK_ELEMENTS // max(window, 1))
        block = _CLAMP_START_ROWS if clamp else max_rows
        results: list[DetectionResult] = []
        ctx = None
        if clamp:
            from detectkit.detectors.statistical._baseline import BaselineContext  # noqa: PLC0415

            ctx = BaselineContext(  # views: the steps write into the padded arrays
                timestamps=timestamps,
                values=values,
                processed_values=processed_values,
                smoothed_values=smoothed_values,
                z=z,
                work=work[window:],
                comps=comps,
                indexes=[past.combo for past in pasts],
                resid=[resid[c, window:] for c in range(n_comp + 1)],
                weight_lut=weight_lut,
                emit_from=emit_from,
            )
        stepping = False
        clean = 0
        start = 0
        while start < n:
            if stepping:
                assert ctx is not None
                result, flagged = self._baseline_point(start, ctx)  # type: ignore[attr-defined]
                if result is not None:
                    results.append(result)
                start += 1
                clean = 0 if flagged else clean + 1
                if clean >= _CLAMP_CLEAN_RUN:
                    stepping, block = False, _CLAMP_START_ROWS
                continue
            stop = min(n, start + block)
            rows = np.arange(start, stop)
            resid[:, window + start : window + stop] = np.nan

            level_windows = work_view[start:stop]
            level_valid = ~np.isnan(level_windows)
            level_count = level_valid.sum(axis=1)
            has_level = np.flatnonzero(~skip[start:stop] & (level_count >= min_samples))
            level = np.full(stop - start, np.nan)
            if has_level.size:
                level[has_level] = rowwise_median(level_windows[has_level], level_valid[has_level])

            # Residual chain, component by component (block rows included).
            lv_rows = rows[has_level]
            offsets = np.zeros((n_comp, stop - start))
            samples = np.zeros((n_comp, stop - start), dtype=np.int64)
            resid[0, window + lv_rows] = z[lv_rows] - level[has_level]
            for c in range(n_comp):
                if lv_rows.size:
                    past = pasts[c].gather(lv_rows, lookback, resid[c, window:])
                    past_valid = ~np.isnan(past)
                    count = past_valid.sum(axis=1)
                    samples[c, has_level] = count
                    enough = np.flatnonzero(count >= min_per_group)
                    if enough.size:
                        offsets[c, has_level[enough]] = rowwise_median(
                            past[enough], past_valid[enough]
                        )
                    resid[c + 1, window + lv_rows] = (
                        resid[c, window + lv_rows] - offsets[c, has_level]
                    )

            windows = final_view[start:stop]
            valid = ~np.isnan(windows)
            count = valid.sum(axis=1)
            has_level_mask = np.zeros(stop - start, dtype=bool)
            has_level_mask[has_level] = True
            emitted = rows >= emit_from
            scorable = np.flatnonzero(has_level_mask & (count >= min_samples) & emitted)
            stats: dict[str, np.ndarray] = {}
            slope = np.zeros(stop - start)
            ess = None
            if scorable.size:
                stats_values = windows[scorable]
                if p.get("detrend") == "linear":
                    row_slope = self._rows_slope(  # type: ignore[attr-defined]
                        stats_values, valid[scorable], ages, weights
                    )
                    slope[scorable] = row_slope
                    shifted = stats_values + row_slope[:, None] * ages[None, :]
                    stats_values = np.where(row_slope[:, None] != 0.0, shifted, stats_values)
                block_stats = self._compute_stats_rows(  # type: ignore[attr-defined]
                    stats_values, weights, valid[scorable]
                )
                for name, arr in block_stats.items():
                    full = np.full(stop - start, np.nan)
                    full[scorable] = arr
                    stats[name] = full
                if weighted:
                    ess = np.zeros(stop - start)
                    ess[scorable] = rowwise_ess(weights, valid[scorable])
            is_scorable = np.zeros(stop - start, dtype=bool)
            is_scorable[scorable] = True

            flagged_at = None
            for off in range(stop - start):
                i = start + off
                if i < emit_from:
                    continue  # history only: its residual is already recorded
                ts, val, proc = timestamps[i], values[i], processed_values[i]
                if skip[i]:
                    reason = "missing_data" if np.isnan(proc) else "outside_transform"
                    results.append(
                        DetectionResult(
                            timestamp=ts,
                            value=val,
                            processed_value=proc,
                            is_anomaly=False,
                            detection_metadata={"reason": reason},
                        )
                    )
                    continue
                if not has_level_mask[off]:
                    results.append(
                        self._insufficient(  # type: ignore[attr-defined]
                            DetectionResult, ts, val, proc, int(level_count[off]), min_samples
                        )
                    )
                    continue
                if not is_scorable[off]:
                    results.append(
                        self._insufficient(  # type: ignore[attr-defined]
                            DetectionResult, ts, val, proc, int(count[off]), min_samples
                        )
                    )
                    continue

                row_level = float(level[off])
                row_offsets: list[float] = []
                profile_meta: list[dict[str, Any]] = []
                for c in range(n_comp):
                    got = int(samples[c, off])
                    if got >= min_per_group:
                        row_offsets.append(float(offsets[c, off]))
                        profile_meta.append(
                            {"group": comps[c], "offset": row_offsets[-1], "samples": got}
                        )
                    else:
                        row_offsets.append(0.0)
                        profile_meta.append(
                            {
                                "group": comps[c],
                                "offset": 0.0,
                                "samples": got,
                                "reason": "insufficient_group_data",
                            }
                        )
                offset = row_level + sum(row_offsets)
                row_stats = {name: float(stats[name][off]) for name, _ in self.STATS}
                current_z = float(z[i])
                result, is_anomaly, lower, upper = self._finish_baseline_point(  # type: ignore[attr-defined]
                    timestamp=ts,
                    value=val,
                    processed=proc,
                    current_z=current_z,
                    level=row_level,
                    offset=offset,
                    stats=row_stats,
                    profile_meta=profile_meta,
                    n_valid=int(count[off]),
                    ess=None if ess is None else round(float(ess[off]), 1),
                    slope=float(slope[off]),
                    smoothed_value=smoothed_values[i],
                )
                results.append(result)
                if clamp and is_anomaly:
                    bound = lower if current_z < lower else upper
                    work[window + i] = bound
                    dev = bound - row_level
                    for c, o in enumerate(row_offsets):
                        resid[c, window + i] = dev
                        dev -= o
                    resid[n_comp, window + i] = dev
                    resid[:, window + i + 1 : window + stop] = np.nan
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

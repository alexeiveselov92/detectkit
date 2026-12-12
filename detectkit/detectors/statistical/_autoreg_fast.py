"""Batched ``detect()`` for ``AutoregDetector``.

The per-point loop in ``autoreg.py`` fits one AR model per point and spends
most of its time in numpy call overhead around small arrays. This path fits a
block of points at once and returns **the same results as the loop, bit for
bit** (the loop stays as the reference and as the fallback):

- A row is batched when its whole fit window is finite: the ``window_size``
  targets before it and their lag vectors, ``work[i - window_size - lags : i]``.
  Then every row has the same ``window_size`` fit rows, so the block's design
  matrices stack into one ``(k, window_size, lags + 1)`` array. Any other row
  (a gap nearby, the series start, a missing value) takes the loop's own step,
  ``_score_point``.
- Each operation repeats the loop's float operations per row: row-wise
  ``mean`` / ``std`` / ``sum`` over contiguous rows (numpy's pairwise sum, as
  on the 1-D arrays), a stacked ``matmul`` whose every slice is the loop's
  2-D product with the same layout, a stacked ``solve`` (LAPACK ``gesv`` per
  matrix) and the prediction as the same 1-D dot product. A singular matrix
  anywhere in a block sends that block through the loop's step (whose
  ``lstsq`` fallback handles it).
- ``stabilization: clamp`` is sequential, as in the windowed path: a block is
  accepted up to and including its first flagged row, and the points after a
  clamp are scored one at a time until ``_CLAMP_CLEAN_RUN`` in a row pass
  unflagged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

# Design-matrix elements per block (rows × window_size × (lags + 1)).
_BLOCK_ELEMENTS = 1 << 18  # ~2 MB of design: larger blocks fall out of cache
_CLAMP_START_ROWS = 16
_CLAMP_CLEAN_RUN = 1  # AR blocks are cheap to restart: resume at once (measured)


@dataclass
class ArContext:
    """The series one ``detect()`` scores; ``work`` is the (clamped) fit history."""

    timestamps: np.ndarray
    values: np.ndarray
    processed: np.ndarray
    work: np.ndarray
    replaced: np.ndarray | None
    preprocessing: dict[str, Any] | None


class FastAutoregMixin:
    """The batched AR pipeline; mixed into ``AutoregDetector``."""

    params: dict[str, Any]

    @staticmethod
    def _fit_rows(
        work: np.ndarray, rows: np.ndarray, lags: int, window: int
    ) -> tuple[np.ndarray, np.ndarray] | None:
        """``(sigma, prediction)`` per row; every row's fit window is full and finite.

        ``None`` when a block matrix is singular (the loop's step then decides).
        """
        k = len(rows)
        m = lags + 1
        spans = sliding_window_view(work, window)  # spans[j] = work[j : j + window]
        y = np.ascontiguousarray(spans[rows - window])

        center = np.mean(y, axis=1)
        scale = np.std(y, axis=1)
        center = np.where(np.isfinite(center), center, 0.0)
        scale = np.where(np.isfinite(scale) & (scale > 0.0), scale, 1.0)

        # Lag column l of row i's design is work[i - window - lags + l : i - lags + l],
        # filled column by column from contiguous spans (C-contiguous like the loop's).
        design = np.empty((k, window, m))
        design[:, :, 0] = 1.0
        for col in range(lags):
            design[:, :, 1 + col] = (spans[rows - window - lags + col] - center[:, None]) / scale[
                :, None
            ]
        y_scaled = (y - center[:, None]) / scale[:, None]

        design_t = design.transpose(0, 2, 1)
        gram = np.matmul(design_t, design)
        trace = np.ascontiguousarray(np.diagonal(gram, axis1=1, axis2=2)).sum(axis=1)
        ridge = 1e-8 * (trace / m)
        gram = gram + ridge[:, None, None] * np.eye(m)
        rhs = np.matmul(design_t, y_scaled[:, :, None])[:, :, 0]
        try:
            coef = np.linalg.solve(gram, rhs[:, :, None])[:, :, 0]
        except np.linalg.LinAlgError:
            return None

        residuals = y_scaled - np.matmul(design, coef[:, :, None])[:, :, 0]
        sigma = np.sqrt(np.sum(residuals**2, axis=1) / max(window - m, 1)) * scale

        features = np.empty((k, m))
        features[:, 0] = 1.0
        features[:, 1:] = (sliding_window_view(work, lags)[rows - lags] - center[:, None]) / scale[
            :, None
        ]
        dots = np.array([float(features[r] @ coef[r]) for r in range(k)])
        return sigma, dots * scale + center

    def _detect_fast(self, ctx: ArContext, emit_from: int) -> list[Any]:
        lags = int(self.params["lags"])
        window = int(self.params["window_size"])
        clamp = self.params.get("stabilization") == "clamp"
        span = window + lags
        n = len(ctx.timestamps)

        max_rows = max(8, _BLOCK_ELEMENTS // (window * (lags + 1)))
        block = _CLAMP_START_ROWS if clamp else max_rows
        results: list[Any] = []
        stepping = False  # scoring point by point after a clamp
        clean = 0
        start = emit_from
        while start < n:
            if stepping:
                result = self._score_point(start, ctx)  # type: ignore[attr-defined]
                results.append(result)
                start += 1
                clean = 0 if result.is_anomaly else clean + 1
                if clean >= _CLAMP_CLEAN_RUN:
                    stepping, block = False, _CLAMP_START_ROWS
                continue

            stop = min(n, start + block)
            rows = np.arange(start, stop)
            # Non-finite points in each row's fit span work[i - span : i].
            base = max(0, start - span)
            bad = np.concatenate([[0], np.cumsum(~np.isfinite(ctx.work[base:stop]))])
            eligible = rows >= span
            if eligible.any():
                hi = bad[rows[eligible] - base]
                lo = bad[rows[eligible] - span - base]
                eligible[eligible] = hi == lo
            eligible &= ~np.isnan(ctx.processed[start:stop])

            slot = np.full(stop - start, -1)
            sigma = pred = None
            if eligible.any():
                fit = self._fit_rows(ctx.work, rows[eligible], lags, window)
                if fit is not None:
                    sigma, pred = fit
                    slot[eligible] = np.arange(int(eligible.sum()))

            flagged_at = None
            for off in range(stop - start):
                i = start + off
                s = int(slot[off])
                if s >= 0:
                    assert sigma is not None and pred is not None
                    result = self._emit_scored(  # type: ignore[attr-defined]
                        i, ctx, window, float(sigma[s]), float(pred[s]), i - span
                    )
                else:
                    result = self._score_point(i, ctx)  # type: ignore[attr-defined]
                results.append(result)
                if clamp and result.is_anomaly:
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

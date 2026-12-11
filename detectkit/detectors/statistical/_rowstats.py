"""Row-wise weighted statistics that reproduce ``detectkit.utils.stats`` exactly.

The windowed detectors score every point against the statistics of its trailing
window. The batched path (``_windowed_fast.py``) lays many windows out as the
rows of one ``(k, window_size)`` matrix, with a boolean ``mask`` selecting each
row's members, and computes all rows' statistics at once.

Every function here returns, for each row, **the same float** the 1-D helper in
``utils/stats.py`` returns for that row's compacted members — bit for bit, not
approximately — so the batched path changes no detection, bound or
``detector_id``. Two facts make that possible:

- Rows are processed in groups of equal member count ``n``. A group compacts to
  a contiguous ``(k, n)`` array whose rows hold the members in their original
  order, so row-wise ``argsort(kind="stable")``, ``cumsum`` (sequential) and
  ``sum`` (pairwise, per row) perform the exact operations of the 1-D calls.
- ``np.interp`` is reproduced with its own C formula (neighbors ``j``/``j+1``
  with ``xp[j] <= x < xp[j+1]``, an exact hit returning ``yp[j]``, the last
  position returning ``yp[-1]``), so no interpolation result differs.

Uniform weights skip the sort: the percentile positions depend only on ``n``,
so the two order statistics the interpolation reads come from
``np.partition`` (O(n) per row instead of O(n log n)).

Callers guarantee finite member values (no NaN/inf inside the mask) and
positive finite weights — the same preconditions as the 1-D helpers. The
equality is enforced by randomized tests against the 1-D helpers.
"""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np

from detectkit.utils.stats import weighted_mean, weighted_percentile, weighted_std

# Groups this small go through the 1-D helpers row by row: same floats, less
# fixed overhead than the batched machinery (warm-up rows have unique counts).
_SMALL_GROUP = 2


def count_groups(mask: np.ndarray) -> Iterator[tuple[np.ndarray, int]]:
    """Yield ``(row_indices, n)`` for each distinct member count ``n > 0``."""
    counts = mask.sum(axis=1)
    for n in np.unique(counts):
        if n > 0:
            yield np.flatnonzero(counts == n), int(n)


def compact(matrix: np.ndarray, mask: np.ndarray, rows: np.ndarray, n: int) -> np.ndarray:
    """The members of *rows* as a contiguous ``(len(rows), n)`` array, in order."""
    if n == matrix.shape[1]:  # every column is a member
        return matrix[rows]
    return matrix[rows][mask[rows]].reshape(len(rows), n)


def compact_columns(column: np.ndarray, mask: np.ndarray, rows: np.ndarray, n: int) -> np.ndarray:
    """Like :func:`compact` for a per-column vector (weights depend on age only).

    When every column is a member the result is a read-only broadcast of
    *column* (stride 0 across rows), which callers may exploit.
    """
    full = np.broadcast_to(column, (len(rows), column.shape[0]))
    if n == column.shape[0]:
        return full
    return full[mask[rows]].reshape(len(rows), n)


def _shared_row(weights: np.ndarray) -> np.ndarray | None:
    """The common row of a stride-0 broadcast (all rows share one weight vector)."""
    if weights.shape[0] > 0 and weights.strides[0] == 0:
        return weights[0]
    return None


def _interp_rows(
    target: float, positions: np.ndarray, sorted_values: np.ndarray, j: np.ndarray
) -> np.ndarray:
    """``np.interp(target, positions[r], sorted_values[r])`` for every row *r*.

    *j* is the per-row index with ``positions[j] <= target < positions[j+1]``
    (``-1`` below the first position).
    """
    k, n = sorted_values.shape
    r = np.arange(k)
    last = n - 1
    jc = np.clip(j, 0, last)
    jn = np.clip(j + 1, 0, last)
    y0 = sorted_values[r, jc]
    y1 = sorted_values[r, jn]
    x0 = positions[r, jc] if positions.ndim == 2 else positions[jc]
    x1 = positions[r, jn] if positions.ndim == 2 else positions[jn]
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        slope = (y1 - y0) / (x1 - x0)
        mid = slope * (target - x0) + y0
    out = np.where(x0 == target, y0, mid)
    out = np.where(j >= last, sorted_values[:, last], out)
    return np.where(j < 0, sorted_values[:, 0], out)


def _percentiles_group(
    values: np.ndarray, weights: np.ndarray | None, targets: tuple[float, ...]
) -> list[np.ndarray]:
    """Percentiles of each row of a compacted ``(k, n)`` group."""
    k, n = values.shape
    if weights is None:
        ones = np.ones(n)
        positions = (np.cumsum(ones) - 0.5 * ones) / ones.sum()
        js = [int(np.searchsorted(positions, t, side="right")) - 1 for t in targets]
        kth = sorted({min(max(j + d, 0), n - 1) for j in js for d in (0, 1)})
        part = np.partition(values, kth, axis=1)
        out = []
        for t, j in zip(targets, js, strict=False):
            jj = np.full(k, j)
            out.append(_interp_rows(t, positions, part, jj))
        # A stable sort orders -0.0 and 0.0 by position; a partition doesn't. Rows
        # holding a negative zero take the 1-D helper so the sign matches too.
        signed = np.flatnonzero(((values == 0) & np.signbit(values)).any(axis=1))
        for row in signed:
            for dst, t in zip(out, targets, strict=False):
                dst[row] = weighted_percentile(values[row], ones, t * 100.0)
        return out
    order = np.argsort(values, axis=1, kind="stable")
    sorted_values = np.take_along_axis(values, order, axis=1)
    shared = _shared_row(weights)
    if shared is not None:
        sorted_weights = shared[order]  # one small vector: a cache-friendly gather
    else:
        sorted_weights = np.take_along_axis(weights, order, axis=1)
    total = sorted_weights.sum(axis=1)
    positions = (np.cumsum(sorted_weights, axis=1) - 0.5 * sorted_weights) / total[:, None]
    return [
        _interp_rows(t, positions, sorted_values, (positions <= t).sum(axis=1) - 1) for t in targets
    ]


def rowwise_percentiles(
    values: np.ndarray,
    weights: np.ndarray | None,
    mask: np.ndarray,
    percentiles: tuple[float, ...],
) -> list[np.ndarray]:
    """Per-row ``weighted_percentile`` of the masked members (NaN for empty rows).

    *weights* is ``None`` (uniform) or a per-column vector of length
    ``values.shape[1]``.
    """
    k = values.shape[0]
    targets = tuple(p / 100.0 for p in percentiles)
    out = [np.full(k, np.nan) for _ in targets]
    for rows, n in count_groups(mask):
        group = compact(values, mask, rows, n)
        if len(rows) <= _SMALL_GROUP:
            w_rows = (
                np.ones((len(rows), n))
                if weights is None
                else compact_columns(weights, mask, rows, n)
            )
            for g, row in enumerate(rows):
                for dst, pct in zip(out, percentiles, strict=False):
                    dst[row] = weighted_percentile(group[g], w_rows[g], pct)
            continue
        w = None if weights is None else compact_columns(weights, mask, rows, n)
        for dst, res in zip(out, _percentiles_group(group, w, targets), strict=False):
            dst[rows] = res
    return out


def rowwise_mean_std(
    values: np.ndarray, weights: np.ndarray | None, mask: np.ndarray, ddof: int = 1
) -> tuple[np.ndarray, np.ndarray]:
    """Per-row ``weighted_mean`` and ``weighted_std(center=mean, ddof)``.

    Uniform weights are explicit ones, exactly like the windowed loop passes them.
    """
    k = values.shape[0]
    mean = np.full(k, np.nan)
    std = np.full(k, np.nan)
    for rows, n in count_groups(mask):
        x = compact(values, mask, rows, n)
        w = np.ones((len(rows), n)) if weights is None else compact_columns(weights, mask, rows, n)
        if len(rows) <= _SMALL_GROUP:
            for g, row in enumerate(rows):
                mean[row] = weighted_mean(x[g], w[g])
                std[row] = weighted_std(x[g], w[g], center=mean[row], ddof=ddof)
            continue
        shared = _shared_row(w)
        if shared is not None:
            # One weight vector for every row: normalize it once, as a 1-D array
            # (a reduction over a stride-0 broadcast may reorder the additions).
            wn: np.ndarray = shared / shared.sum()
            wn_sq = np.sum(wn**2)
        else:
            wn = w / w.sum(axis=1)[:, None]
            wn_sq = np.sum(wn**2, axis=1)
        m = np.sum(x * wn, axis=1)
        variance = np.sum(wn * (x - m[:, None]) ** 2, axis=1)
        if ddof == 1:
            correction = 1.0 - wn_sq
            with np.errstate(divide="ignore", invalid="ignore"):
                variance = np.where(correction > 1e-12, variance / correction, variance)
        mean[rows] = m
        std[rows] = np.sqrt(variance)
    return mean, std


def rowwise_ess(weights: np.ndarray | None, mask: np.ndarray) -> np.ndarray:
    """Per-row Kish effective sample size of the masked members' weights."""
    k = mask.shape[0]
    out = np.zeros(k)
    for rows, n in count_groups(mask):
        w = np.ones((len(rows), n)) if weights is None else compact_columns(weights, mask, rows, n)
        shared = _shared_row(w)
        if shared is not None:
            total = np.full(len(rows), shared.sum())
            squares = np.full(len(rows), np.sum(shared**2))
        else:
            total = w.sum(axis=1)
            squares = np.sum(w**2, axis=1)
        # Scalar ``total ** 2`` (C pow) can differ from the array square in the
        # last bit; square each row's total the way the 1-D helper does.
        for g, row in enumerate(rows):
            out[row] = total[g] ** 2 / squares[g]
    return out

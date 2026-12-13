"""Write a hand-tuned detector config back into a metric YAML — safely.

The single mutation seam for ``dtk tune``. Mirrors the validate-before-write
discipline of ``autotune/config_emitter.py`` (PyYAML only, no round-trip
dependency) but, unlike autotune, edits the metric **in place** — so it first
**archives the previous YAML verbatim** under ``metrics/.history/<metric>/`` and
only overwrites after the new config validates. A broken or unparseable config
never lands; the original is always recoverable from the archive.

Write-back **merges**: each tuned detector rewrites only its own slot in the
metric's ``detectors:`` list; every detector the cockpit didn't touch (a
``manual_bounds`` floor, a ``prophet``/``timesfm`` detector, another windowed
detector) is preserved **verbatim**. This is the fix for the earlier bug where the
whole list was replaced with the single tuned detector — silently dropping the
others and, when an alert used ``min_detectors >= 2``, permanently killing it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from detectkit.config.metric_config import MetricConfig
from detectkit.config.metric_io import (
    archive_metric_text,
    metric_stamp,
    unwrap_metric_mapping,
    write_text_atomic,
)
from detectkit.detectors.factory import DetectorFactory

# The detector types the interactive tuner can emit: the windowed statistical
# detectors, the stateless manual_bounds (lower/upper threshold) detector, and
# the prediction-based autoreg. Hand-synced with payload._TUNABLE_TYPES.
_TUNABLE_TYPES = {"mad", "zscore", "iqr", "manual_bounds", "autoreg"}

# Execution-only params the tuner never surfaces: they steer the pipeline (when to
# start detecting / how big a batch), not the detection maths, so the detector
# constructor rejects them. Carried over verbatim from the slot being retuned, but
# stripped before constructing the detector for validation.
_EXECUTION_PARAMS = ("start_time", "batch_size")

_RULE = "# " + "─" * 61


@dataclass(frozen=True)
class TunedDetector:
    """One detector the cockpit is writing back, plus the slot it edits.

    ``index`` is the position in the metric's existing ``detectors:`` list this
    detector replaces; ``None`` (or an out-of-range index) means "append a new
    detector", so the existing ones are always preserved.
    """

    type: str
    params: dict[str, Any]
    index: int | None = None


@dataclass(frozen=True)
class AppliedConfig:
    """Result of applying a tuned config: the metric, the file paths, and what changed."""

    metric: str
    saved: Path
    archived: Path
    # Detector types written this Apply and those left untouched (preserved verbatim),
    # so the CLI can reassure the user that a multi-detector metric kept its others.
    updated: tuple[str, ...] = ()
    preserved: tuple[str, ...] = ()


def _first_alerting_block(body: dict[str, Any]) -> dict[str, Any] | None:
    """The metric's first alerting config (the YAML allows a dict or a list)."""
    alerting = body.get("alerting")
    if isinstance(alerting, dict):
        return alerting
    if isinstance(alerting, list) and alerting and isinstance(alerting[0], dict):
        return alerting[0]
    return None


def _apply_consecutive(body: dict[str, Any], consecutive: int) -> None:
    """Set ``consecutive_anomalies`` on the metric's first alerting config.

    Does nothing when the metric has no ``alerting`` block — tuning never invents
    alerting that wasn't configured.
    """
    block = _first_alerting_block(body)
    if block is not None:
        block["consecutive_anomalies"] = consecutive


def _apply_anomaly_window(
    body: dict[str, Any], anomaly_window: str | None, min_anomaly_share: float | None
) -> None:
    """Write the fraction alert rule into the first alerting config (issue #101).

    Sets the pair together or removes both — never leaves a half-pair, which
    ``AlertConfig`` rejects. Does nothing when the metric has no ``alerting``
    block (tuning never invents alerting).
    """
    if (anomaly_window is None) != (min_anomaly_share is None):
        raise ValueError("anomaly_window and min_anomaly_share must be set together")
    block = _first_alerting_block(body)
    if block is None:
        return
    if anomaly_window is not None and min_anomaly_share is not None:
        block["anomaly_window"] = anomaly_window
        block["min_anomaly_share"] = min_anomaly_share
    else:
        block.pop("anomaly_window", None)
        block.pop("min_anomaly_share", None)


def _changed_line(updated: list[str], preserved: list[str]) -> str:
    """The header line stating exactly which detectors were rewritten vs kept.

    Honest about a multi-detector metric: the previous "Only the detector block was
    changed" masked that the whole list was replaced (dropping the others). Now it
    names what was updated and what was preserved verbatim.
    """
    upd = ", ".join(updated) if updated else "none"
    line = f"# Updated detector(s): {upd}"
    if preserved:
        line += f"; preserved verbatim: {', '.join(preserved)}"
    line += ". The alert consecutive window may also have changed."
    return line


def _header(
    metric: str, archive_rel: str, stamp: str, updated: list[str], preserved: list[str]
) -> str:
    return "\n".join(
        [
            _RULE,
            f"# Hand-tuned via `dtk tune`  ({stamp})",
            f"# Previous config archived at: {archive_rel}",
            _changed_line(updated, preserved),
            f"# Reproduce: dtk tune --select {metric}",
            _RULE,
        ]
    )


def _merge_detector(existing: list[Any], td: TunedDetector) -> tuple[dict[str, Any], int, str]:
    """Validate one tuned detector and return ``(new_dict, slot, preserved_from)``.

    ``slot`` is the index it lands at (its own index when in range, else the append
    position). Execution params (``start_time`` / ``batch_size``) the cockpit never
    exposes are carried over from the slot it replaces so a retune doesn't silently
    drop them. Raises ``ValueError`` (writing nothing upstream) on a bad type/params.
    """
    dtype = td.type.lower()
    if dtype not in _TUNABLE_TYPES:
        raise ValueError(
            f"detector type '{td.type}' is not tunable; "
            f"choose one of: {', '.join(sorted(_TUNABLE_TYPES))}"
        )
    # Strip non-param keys that may ride along from the client, then validate the
    # params by actually constructing the detector (its `_validate_params` runs).
    params = {k: v for k, v in td.params.items() if k not in ("type", "consecutive_anomalies")}

    idx = td.index
    old_params: dict[str, Any] = {}
    if idx is not None and 0 <= idx < len(existing):
        slot = idx  # replace this slot
        entry = existing[idx]
        if isinstance(entry, dict) and isinstance(entry.get("params"), dict):
            old_params = entry["params"]
    else:
        slot = len(existing)  # append (out-of-range / None index)
    # Carry over execution-only params the tuner doesn't surface (start_time picks up
    # detection; batch_size is a throughput knob) so re-tuning doesn't wipe them.
    for k in _EXECUTION_PARAMS:
        if k in old_params and k not in params:
            params[k] = old_params[k]

    # Validate by constructing the detector — but the constructor only takes
    # algorithm params, so strip the execution params first (they're re-emitted, not
    # validated, exactly as the pipeline treats them).
    algo = {k: v for k, v in params.items() if k not in _EXECUTION_PARAMS}
    DetectorFactory.create(dtype, algo)  # raises ValueError on bad params
    return {"type": dtype, "params": params}, slot, dtype


@dataclass(frozen=True)
class MergedConfig:
    """A metric document with tuned detectors merged in, validated, not yet written."""

    raw: dict[str, Any]  # the whole document (nested ``metric:`` form kept)
    config: MetricConfig
    updated: tuple[str, ...]
    preserved: tuple[str, ...]


def merge_tuned_config(
    original_text: str,
    *,
    detectors: list[TunedDetector],
    consecutive_anomalies: int | None = None,
    anomaly_window_update: tuple[str | None, float | None] | None = None,
    source: str = "metric config",
) -> MergedConfig:
    """Merge tuned detector(s) + alert-rule changes into a metric's YAML text.

    Pure: validates every tuned detector and the whole body, touches no file.
    The write-back (:func:`apply_tuned_config`) and the hosted platform's autotune
    proposal share it, so both produce the same merged config.
    """
    if not detectors:
        raise ValueError("no detector to apply")

    if consecutive_anomalies is not None and consecutive_anomalies < 1:
        raise ValueError("consecutive_anomalies must be at least 1")

    raw = yaml.safe_load(original_text)
    if not isinstance(raw, dict):
        raise ValueError(f"metric config is empty or malformed: {source}")

    # Support the nested `metric: { ... }` form (shared unwrap; the body is a
    # reference into `raw`, so edits below land inside the original document).
    body: dict[str, Any] = unwrap_metric_mapping(raw)

    existing = body.get("detectors")
    merged: list[Any] = list(existing) if isinstance(existing, list) else []

    # Validate + merge each tuned detector. In-range indices replace their slot;
    # out-of-range/None indices append (preserving all existing detectors either way).
    updated_slots: set[int] = set()
    updated_types: list[str] = []
    for td in detectors:
        new_det, slot, dtype = _merge_detector(merged, td)
        if slot < len(merged):
            merged[slot] = new_det
        else:
            merged.append(new_det)
        updated_slots.add(slot)
        updated_types.append(dtype)

    body["detectors"] = merged
    preserved_types = [
        str(d.get("type"))
        for i, d in enumerate(merged)
        if i not in updated_slots and isinstance(d, dict)
    ]

    if consecutive_anomalies is not None:
        _apply_consecutive(body, consecutive_anomalies)
    if anomaly_window_update is not None:
        _apply_anomaly_window(body, anomaly_window_update[0], anomaly_window_update[1])

    # Validate the whole metric.
    validated = MetricConfig.model_validate(body)
    return MergedConfig(raw, validated, tuple(updated_types), tuple(preserved_types))


def apply_tuned_config(
    *,
    original_path: Path,
    project_root: Path,
    detectors: list[TunedDetector],
    consecutive_anomalies: int | None = None,
    anomaly_window_update: tuple[str | None, float | None] | None = None,
    now: datetime | None = None,
) -> AppliedConfig:
    """Validate, archive, then re-emit ``original_path`` with the tuned detector(s) merged in.

    **Merges** rather than replaces: each :class:`TunedDetector` rewrites only its
    own slot (by ``index``) and every other detector in the metric — a
    ``manual_bounds`` floor, a ``prophet``/``timesfm`` detector, or another tuned
    detector the user didn't touch — is kept **verbatim**. This is the fix for the
    silent data-loss bug where the whole ``detectors:`` list was overwritten with
    the single tuned detector (which quietly killed a ``min_detectors >= 2`` alert).

    Returns the :class:`AppliedConfig` (metric name + written/archive paths + the
    detector types updated vs preserved). Raises ``ValueError`` (writing nothing) on
    an unknown/untunable detector type, invalid detector params, an empty detector
    list, or a config body that fails ``MetricConfig`` validation.

    ``anomaly_window_update`` drives the fraction alert rule (issue #101):
    ``None`` leaves the metric's existing pair untouched (legacy callers);
    ``(window, share)`` writes the pair; ``(None, None)`` removes it. The pair
    is always written/removed together — never a half-pair.
    """
    original_text = original_path.read_text(encoding="utf-8")
    merged = merge_tuned_config(
        original_text,
        detectors=detectors,
        consecutive_anomalies=consecutive_anomalies,
        anomaly_window_update=anomaly_window_update,
        source=str(original_path),
    )
    metric_name = merged.config.name
    updated_types, preserved_types = list(merged.updated), list(merged.preserved)

    stamp = metric_stamp(now)
    # Shared, collision-safe archive seam (config/metric_io.py) — a UI save and
    # this Apply landing in the same UTC second keep both snapshots.
    archive_path = archive_metric_text(project_root, metric_name, original_text, stamp=stamp)

    try:
        archive_rel = str(archive_path.relative_to(project_root))
    except ValueError:
        archive_rel = str(archive_path)

    yaml_body = yaml.safe_dump(
        merged.raw, sort_keys=False, default_flow_style=False, allow_unicode=True
    )
    new_text = (
        f"{_header(metric_name, archive_rel, stamp, updated_types, preserved_types)}\n{yaml_body}"
    )
    write_text_atomic(original_path, new_text)

    return AppliedConfig(
        metric=metric_name,
        saved=original_path,
        archived=archive_path,
        updated=tuple(updated_types),
        preserved=tuple(preserved_types),
    )

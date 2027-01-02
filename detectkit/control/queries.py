"""Read queries over one project: the single seam every door reads through.

Each function takes a :class:`~detectkit.control.project.ProjectHandle` plus
its own arguments and returns a JSON-serializable ``dict``. There are two
families:

- **The agent-facing reads** (``list_metrics`` … ``get_server_info``): every
  timestamp an ISO-8601 UTC string and every number a plain ``float``/``int``/
  ``None`` (see :mod:`detectkit.control.serialize`). ``dtk mcp`` exposes them
  one-to-one as tools; the hosted platform's ``/api/v1`` and ``/mcp`` will too.
- **The cockpit reads** (``overview`` … ``clean_preview``): the payload shapes
  the ``dtk ui`` page renders (ms-epoch timestamps, the report HTML).

**Scope.** Agent-facing reads resolve metrics through
``ProjectHandle.require_metric`` — a name outside the handle's selector is
refused, not widened; ``list_metrics`` / ``get_project_status`` intersect their
own selector with that scope. Cockpit reads look metrics up in the same handle
and answer "unknown metric" for anything else.

Nothing here writes: no filesystem writes, no DDL, only ``SELECT``s, each under
the handle's lock (the manager holds one connection).
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from detectkit import __version__
from detectkit.alerting.scope import alert_detector_ids
from detectkit.autotune.labels import incidents_to_display, newest_labels_file, parse_labels_file
from detectkit.cli.commands.run import select_metrics
from detectkit.config.metric_config import resolve_loading_delay_seconds, resolve_source_profile
from detectkit.control.alert_groups import (  # noqa: F401  (re-exported reads)
    get_alert_group,
    groups_for_event,
    list_alert_groups,
)
from detectkit.control.describe import describe_metric
from detectkit.control.errors import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
)
from detectkit.control.health import summarize
from detectkit.control.jobs import JobManager
from detectkit.control.metric_files import text_digest
from detectkit.control.overview import (
    _alert_rule_summary,
    build_metric_row,
    build_overview_payload,
    resolve_metric_location,
)
from detectkit.control.project import MetricEntry, ProjectHandle
from detectkit.control.serialize import clamp_limit, ms_to_iso, num_or_none, parse_iso, to_iso
from detectkit.control.time_range import WindowError, parse_window
from detectkit.detectors.factory import DetectorFactory
from detectkit.orchestration.task_manager._types import make_alert_config_id
from detectkit.reporting import build_report_payload, render_report_html
from detectkit.reporting.builder import _ms, record_from_row, replay_alert_events, resolve_window
from detectkit.utils.datetime_utils import now_utc_naive
from detectkit.utils.json_utils import json_dumps_sorted, json_loads

_DATAPOINTS_DEFAULT_LIMIT = 1000
_DATAPOINTS_HARD_CAP = 5000
_DETECTIONS_DEFAULT_LIMIT = 1000
_DETECTIONS_HARD_CAP = 5000
_PROJECT_STATUS_DEFAULT_LIMIT = 50
_PROJECT_STATUS_HARD_CAP = 200
_AUTOTUNE_DEFAULT_LIMIT = 5
_AUTOTUNE_HARD_CAP = 50


def _safe_json(value: Any) -> Any:
    """Parse a stored JSON-string column, or ``None`` on absence/corruption."""
    if value is None:
        return None
    try:
        return json_loads(value)
    except (ValueError, TypeError):
        return None


def _require_window(window: str) -> None:
    """Refuse a window outside the shared grammar (``control/time_range.py``)."""
    try:
        parse_window(window, now_utc_naive())
    except WindowError as exc:
        raise InvalidRequestError(str(exc)) from exc


def _status_row_public(row: dict[str, Any]) -> dict[str, Any]:
    """Project a ``build_metric_row`` row to the tool contract (ms-epoch -> ISO strings)."""
    out = dict(row)
    out["last_point"] = ms_to_iso(row.get("last_point"))
    out["first_point_in_window"] = ms_to_iso(row.get("first_point_in_window"))
    alerts = dict(row.get("alerts") or {})
    alerts["last_ts"] = ms_to_iso(alerts.get("last_ts"))
    out["alerts"] = alerts
    out["spark"] = [[ms_to_iso(t), v] for t, v in (row.get("spark") or [])]
    out["spark_anoms"] = [ms_to_iso(t) for t in (row.get("spark_anoms") or [])]
    return out


# ---------------------------------------------------------------------------
# 1. list_metrics
# ---------------------------------------------------------------------------
def list_metrics(project: ProjectHandle, selector: str = "*") -> dict[str, Any]:
    try:
        matched = select_metrics(selector, project.project_root)
    except ValueError as exc:
        raise InvalidRequestError(f"Error in selector {selector!r}: {exc}") from exc

    metrics_dir = project.project_root / "metrics"
    rows: list[dict[str, Any]] = []
    for path, config in matched:
        if config.name not in project.metric_names:
            continue  # outside this server's --select session scope
        dir_str, file_str = resolve_metric_location(path, project.project_root, metrics_dir)
        rows.append(
            {
                "name": config.name,
                "dir": dir_str,
                "file": file_str,
                "tags": list(config.tags) if config.tags else [],
                "enabled": config.enabled,
                "interval_seconds": config.get_interval().seconds,
                "detector_types": [d.type for d in config.detectors],
                "alert_summary": _alert_rule_summary(config.alerting),
                "lineage": config.lineage.to_public() if config.lineage else None,
            }
        )
    rows.sort(key=lambda r: str(r["name"]))
    return {
        "selector": selector,
        "scope_selector": project.selector,
        "count": len(rows),
        "metrics": rows,
    }


# ---------------------------------------------------------------------------
# 2. get_metric
# ---------------------------------------------------------------------------
def get_metric(project: ProjectHandle, name: str) -> dict[str, Any]:
    path, config = project.require_metric(name)

    sql_text: str | None
    sql_error: str | None
    try:
        sql_text = config.get_query_text(project.project_root)
        sql_error = None
    except Exception as exc:  # noqa: BLE001 - surfaced as a field, not a raised error
        sql_text = None
        sql_error = str(exc)

    try:
        file_rel = str(path.relative_to(project.project_root))
    except ValueError:
        file_rel = str(path)

    return {
        "name": config.name,
        "file": file_rel,
        "description": config.description,
        "enabled": config.enabled,
        "tags": list(config.tags) if config.tags else [],
        "interval_seconds": config.get_interval().seconds,
        "loading": {
            "loading_start_time": config.loading_start_time,
            "loading_batch_size": config.loading_batch_size,
            "loading_delay_seconds": resolve_loading_delay_seconds(
                config.loading_delay, project.project_config.loading_delay
            ),
            # Hybrid-mode source profile NAME only (never connection details —
            # those live in profiles.yml, which this tool never reads).
            "source_profile": resolve_source_profile(
                config.source_profile, project.project_config.source_profile
            ),
        },
        "seasonality_columns": list(config.seasonality_columns or []),
        "detectors": [{"type": d.type, "params": dict(d.params)} for d in config.detectors],
        # AlertConfig carries channel NAMES only (`channels: list[str]`) — the
        # actual channel configs/secrets live in profiles.yml's alert_channels,
        # which this tool never touches.
        "alerting": [a.model_dump(mode="json") for a in (config.alerting or [])],
        "ai_context": config.ai_context.model_dump() if config.ai_context else None,
        "lineage": config.lineage.to_public() if config.lineage else None,
        "false_alert_budget": config.false_alert_budget,
        "sql_source": "inline" if config.query is not None else "file",
        "query_file": str(config.query_file) if config.query_file else None,
        "sql": sql_text,
        "sql_error": sql_error,
    }


# ---------------------------------------------------------------------------
# 3. get_metric_status
# ---------------------------------------------------------------------------
def get_metric_status(
    project: ProjectHandle, name: str, window: str = "7d", shared: bool = True
) -> dict[str, Any]:
    """One metric's status row. ``shared=False`` always computes (the overview cache,
    which keeps its own rows and rebuilds them for the clock-dependent fields)."""
    path, config = project.require_metric(name)
    internal = project.require_internal()
    _require_window(window)

    def build() -> dict[str, Any]:
        with project.lock:
            row = build_metric_row(
                project_config=project.project_config,
                project_root=project.project_root,
                metric_path=path,
                config=config,
                internal=internal,
                window_preset=window,
            )
        return _status_row_public(row)

    if not shared:
        return build()
    return dict(_shared(project, ("status", name, id(config), window), [name], build))


# ---------------------------------------------------------------------------
# 4. get_project_status
# ---------------------------------------------------------------------------
def get_project_status(
    project: ProjectHandle, window: str = "7d", selector: str = "*", limit: int = 50
) -> dict[str, Any]:
    internal = project.require_internal()
    _require_window(window)
    try:
        matched = select_metrics(selector, project.project_root)
    except ValueError as exc:
        raise InvalidRequestError(f"Error in selector {selector!r}: {exc}") from exc

    in_scope = [(p, c) for p, c in matched if c.name in project.metric_names]
    in_scope.sort(key=lambda pc: pc[1].name)
    effective_limit = clamp_limit(
        limit, default=_PROJECT_STATUS_DEFAULT_LIMIT, hard_cap=_PROJECT_STATUS_HARD_CAP
    )

    rows: list[dict[str, Any]] = []
    with project.lock:
        for path, config in in_scope[:effective_limit]:
            row = build_metric_row(
                project_config=project.project_config,
                project_root=project.project_root,
                metric_path=path,
                config=config,
                internal=internal,
                window_preset=window,
            )
            rows.append(_status_row_public(row))

    return {
        "window": window,
        "selector": selector,
        "scope_selector": project.selector,
        "total_metrics": len(in_scope),
        "returned": len(rows),
        # label-free: how many returned metrics are alerting / noisy / stale / … now
        "health": summarize(rows),
        "metrics": rows,
    }


# ---------------------------------------------------------------------------
# 5. query_datapoints
# ---------------------------------------------------------------------------
def query_datapoints(
    project: ProjectHandle,
    metric: str,
    from_ts: str | None = None,
    to_ts: str | None = None,
    limit: int = 1000,
) -> dict[str, Any]:
    _path, config = project.require_metric(metric)
    internal = project.require_internal()
    effective_limit = clamp_limit(
        limit, default=_DATAPOINTS_DEFAULT_LIMIT, hard_cap=_DATAPOINTS_HARD_CAP
    )
    interval_seconds = config.get_interval().seconds
    from_dt = parse_iso(from_ts) if from_ts else None
    to_dt = parse_iso(to_ts) if to_ts else None

    with project.lock:
        end = to_dt if to_dt is not None else internal.get_last_datapoint_timestamp(metric)
        if end is None:
            return {"metric": metric, "count": 0, "points": []}
        # FINDING C: clamp the fetch start to the newest `effective_limit`
        # grid points even when `from_ts` reaches further back — the result
        # is capped to the same newest `effective_limit` points below
        # regardless, so a wide `from_ts` would otherwise materialize a span
        # only to throw almost all of it away.
        window_start = end - timedelta(seconds=interval_seconds * effective_limit)
        start = max(from_dt, window_start) if from_dt is not None else window_start
        to_exclusive = end + timedelta(seconds=interval_seconds)
        dp = internal.load_datapoints(metric, start, to_exclusive)

    ts_arr = dp["timestamp"]
    val_arr = dp["value"]
    points = [
        {"timestamp": to_iso(ts_arr[i]), "value": num_or_none(val_arr[i])}
        for i in range(len(ts_arr))
    ]
    points.reverse()  # newest first
    points = points[:effective_limit]
    return {"metric": metric, "count": len(points), "points": points}


# ---------------------------------------------------------------------------
# 6. query_detections
# ---------------------------------------------------------------------------
def query_detections(
    project: ProjectHandle,
    metric: str,
    detector_id: str | None = None,
    from_ts: str | None = None,
    to_ts: str | None = None,
    anomalies_only: bool = False,
    limit: int = 1000,
) -> dict[str, Any]:
    _path, config = project.require_metric(metric)
    internal = project.require_internal()
    effective_limit = clamp_limit(
        limit, default=_DETECTIONS_DEFAULT_LIMIT, hard_cap=_DETECTIONS_HARD_CAP
    )
    interval_seconds = config.get_interval().seconds
    from_dt = parse_iso(from_ts) if from_ts else None
    to_dt = parse_iso(to_ts) if to_ts else None

    with project.lock:
        end = to_dt if to_dt is not None else internal.get_last_datapoint_timestamp(metric)
        if end is None:
            return {"metric": metric, "detector_id": detector_id, "count": 0, "detections": []}
        # FINDING C: same clamp as query_datapoints, EXCEPT when
        # anomalies_only=True — there the post-filter can thin out the fetched
        # rows a lot, so clamping the fetch to the newest `effective_limit`
        # grid points first could silently miss anomalies further back that
        # a wide `from_ts` was deliberately asking for. Keep that one path's
        # fetch wide (see the tool docstring in server.py).
        window_start = end - timedelta(seconds=interval_seconds * effective_limit)
        if from_dt is None:
            start = window_start
        elif anomalies_only:
            start = from_dt
        else:
            start = max(from_dt, window_start)
        to_exclusive = end + timedelta(seconds=interval_seconds)
        rows = internal.load_detections(metric, detector_id, start, to_exclusive)

    if anomalies_only:
        rows = [r for r in rows if bool(r["is_anomaly"])]

    out = [
        {
            "timestamp": to_iso(r["timestamp"]),
            "detector_id": r["detector_id"],
            "detector_name": r["detector_name"],
            "is_anomaly": bool(r["is_anomaly"]),
            "value": num_or_none(r.get("value")),
            "processed_value": num_or_none(r.get("processed_value")),
            "confidence_lower": num_or_none(r.get("confidence_lower")),
            "confidence_upper": num_or_none(r.get("confidence_upper")),
        }
        for r in rows
    ]
    out.reverse()  # newest first
    out = out[:effective_limit]
    return {"metric": metric, "detector_id": detector_id, "count": len(out), "detections": out}


# ---------------------------------------------------------------------------
# 7. replay_alerts
# ---------------------------------------------------------------------------
def replay_alerts(
    project: ProjectHandle,
    metric: str,
    from_ts: str | None = None,
    to_ts: str | None = None,
) -> dict[str, Any]:
    _path, config = project.require_metric(metric)
    internal = project.require_internal()
    interval_seconds = config.get_interval().seconds
    from_dt = parse_iso(from_ts) if from_ts else None
    to_dt = parse_iso(to_ts) if to_ts else None

    with project.lock:
        start, end = resolve_window(internal, metric, interval_seconds, from_dt, to_dt)
        if start is None or end is None:
            return {"metric": metric, "period": None, "count": 0, "events": []}
        to_exclusive = end + timedelta(seconds=interval_seconds)

        dp = internal.load_datapoints(metric, start, to_exclusive)
        ts_arr, val_arr = dp["timestamp"], dp["value"]
        value_at = {
            np.datetime64(ts, "ms"): num_or_none(v) for ts, v in zip(ts_arr, val_arr, strict=False)
        }

        end_ms = _ms(end)
        det_rows = internal.load_detections(metric, None, start, to_exclusive)
        det_rows = [r for r in det_rows if _ms(r["timestamp"]) <= end_ms]
        records = [record_from_row(r) for r in det_rows]

        loading_delay = resolve_loading_delay_seconds(
            config.loading_delay, project.project_config.loading_delay
        )
        pairs = replay_alert_events(
            config,
            internal,
            records,
            value_at,
            start,
            end,
            project.project_config.name,
            loading_delay_seconds=loading_delay,
        )

    events: list[dict[str, Any]] = []
    for config_id, event in sorted(pairs, key=lambda pair: _ms(pair[1].timestamp)):
        ad = event.alert_data
        events.append(
            {
                "kind": event.kind,  # "anomaly" | "recovery" | "no_data"
                "timestamp": to_iso(event.timestamp),
                "direction": ad.direction or "none",
                "value": num_or_none(ad.value),
                "confidence_lower": num_or_none(ad.confidence_lower),
                "confidence_upper": num_or_none(ad.confidence_upper),
                "severity": float(ad.severity or 0.0),
                "consecutive_count": int(ad.consecutive_count or 0),
                "detector_name": ad.detector_name,
                "onset": to_iso(ad.onset_timestamp) if ad.onset_timestamp is not None else None,
                "streak_capped": bool(ad.streak_capped),
                "alert_config_id": config_id,
            }
        )
    return {
        "metric": metric,
        "period": {"start": to_iso(start), "end": to_iso(end)},
        "count": len(events),
        "events": events,
    }


# ---------------------------------------------------------------------------
# 8. get_autotune_history
# ---------------------------------------------------------------------------
def get_autotune_history(
    project: ProjectHandle, metric: str, limit: int = 5, include_decision_log: bool = False
) -> dict[str, Any]:
    project.require_metric(metric)
    internal = project.require_internal()
    effective_limit = clamp_limit(
        limit, default=_AUTOTUNE_DEFAULT_LIMIT, hard_cap=_AUTOTUNE_HARD_CAP
    )

    with project.lock:
        rows = internal.get_autotune_runs(metric)  # newest first already

    runs: list[dict[str, Any]] = []
    for r in rows[:effective_limit]:
        entry: dict[str, Any] = {
            "run_id": r.get("run_id"),
            "created_at": to_iso(r.get("created_at")),
            "status": r.get("status"),
            "mode": r.get("mode"),
            "scoring_metric": r.get("scoring_metric"),
            "score": num_or_none(r.get("score")),
            "training_period_start": to_iso(r.get("training_period_start")),
            "training_period_end": to_iso(r.get("training_period_end")),
            "chosen_detector_type": r.get("chosen_detector_type"),
            "chosen_detector_params": _safe_json(r.get("chosen_detector_params_json")),
            "chosen_seasonality": _safe_json(r.get("chosen_seasonality_json")),
            "winning_detector_id": r.get("winning_detector_id"),
            "error_message": r.get("error_message"),
        }
        if include_decision_log:
            entry["decision_log"] = _safe_json(r.get("decision_log_json"))
        runs.append(entry)
    return {"metric": metric, "count": len(runs), "runs": runs}


# ---------------------------------------------------------------------------
# 9. get_incidents
# ---------------------------------------------------------------------------
def get_incidents(project: ProjectHandle, metric: str) -> dict[str, Any]:
    config = project.require_metric(metric)[1]
    incidents_dir = project.project_root / "incidents" / metric
    labels_path = newest_labels_file(incidents_dir)
    if labels_path is None:
        return {"metric": metric, "labels_file": None, "count": 0, "incidents": []}

    interval_seconds = config.get_interval().seconds
    try:
        labels = parse_labels_file(
            labels_path, interval_seconds=interval_seconds, metric_name=metric
        )
    except Exception as exc:
        raise InvalidRequestError(f"Could not parse labels file {labels_path}: {exc}") from exc

    try:
        labels_rel = str(labels_path.relative_to(project.project_root))
    except ValueError:
        labels_rel = str(labels_path)

    display = incidents_to_display(labels)
    return {
        "metric": metric,
        "labels_file": labels_rel,
        "count": len(display),
        "incidents": display,
    }


# ---------------------------------------------------------------------------
# 10. get_server_info
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# get_related_metrics (RFC 0002 phase 1: structural relations only)
# ---------------------------------------------------------------------------
def get_related_metrics(project: ProjectHandle, name: str) -> dict[str, Any]:
    """How the other in-scope metrics relate to *name* by structure (declared + SQL)."""
    from detectkit.config.lineage import structural_relations  # noqa: PLC0415
    from detectkit.control.relations import metric_scopes, scope_source_indexes  # noqa: PLC0415

    _path, me = project.require_metric(name)
    configs = [config for _p, config in project.metrics]
    indexes = scope_source_indexes(project, configs)
    mine = [indexes[scope] for scope in sorted(metric_scopes(project, me))]
    my_tables, my_error = mine[0].sources[name]
    found: dict[str, set[str]] = {}
    shared: set[str] = set()
    peers: set[str] = set()
    for index in mine:
        for other, tables in index.same_source(name).items():
            found.setdefault(other, set()).update(tables)
        shared.update(index.shared)
        peers.update(index.sources)
    same_source = [{"metric": other, "tables": sorted(found[other])} for other in sorted(found)]
    return {
        "metric": name,
        "lineage": me.lineage.to_public() if me.lineage else None,
        "structural": structural_relations(name, configs),
        "sources": my_tables,
        "sources_error": my_error,
        "shared_tables": sorted(t for t in shared if t in set(my_tables or [])),
        "same_source": same_source,
        "learned": _learned_for(project, name),
        "looks_derived": _derived_for(project, name),
        "scope_metrics": len(peers),
    }


def _learned_for(project: ProjectHandle, name: str) -> list[dict[str, Any]]:
    """*name*'s learned co-anomaly links, both directions (``[]`` without the table)."""
    internal = project.internal
    if internal is None:
        return []
    with project.lock:
        rows = internal.load_metric_links()
    out = []
    for r in rows:
        if name not in (r["metric_name"], r["linked_metric"]):
            continue
        outgoing = r["metric_name"] == name
        out.append(
            {
                "metric": r["linked_metric"] if outgoing else r["metric_name"],
                # out: the other metric breaks when this one does; in: the reverse
                "direction": "out" if outgoing else "in",
                "share": num_or_none(r["share"]),
                "lift": num_or_none(r["lift"]),
                "p_value": num_or_none(r["p_value"]),
                "episodes": int(r["episodes"]),
                "co_episodes": int(r["co_episodes"]),
                "lag_seconds": num_or_none(r.get("lag_seconds")),
                "learned_at": to_iso(r.get("created_at")),
                "window_start": to_iso(r.get("window_start")),
                "window_end": to_iso(r.get("window_end")),
            }
        )
    return sorted(out, key=lambda x: (x["metric"], x["direction"]))


# ---------------------------------------------------------------------------
# list_anomaly_events / get_anomaly_event (RFC 0002 phase 2: events on read)
# ---------------------------------------------------------------------------
_EVENTS_DEFAULT_LIMIT = 50
_EVENTS_HARD_CAP = 500
#: About how many stored rows a project-wide read holds in memory at once. A detection
#: row is a dict with its metadata, 1-2 KiB in Python, so this keeps one read near
#: 100 MiB however many metrics the project has and however long the range is.
_SCAN_MAX_ROWS = 50_000


def _read_chunks(
    configs: list[Any], window: str, now: datetime, with_detections: bool = True
) -> list[list[Any]]:
    """*configs* in order, split so that each part reads about ``_SCAN_MAX_ROWS`` rows.

    The estimate is the range over the metric's interval, times its detectors: an
    upper bound (gaps and a shorter history only make it smaller). A metric that is
    over the limit alone is a part of its own. Without a start (``all``) the reads are
    per metric anyway (:func:`_batched_window_reads`), so each metric is its own part.
    """
    parsed = parse_window(window, now)
    if parsed.start is None:
        return [[c] for c in configs]
    seconds = max(0.0, ((parsed.end or now) - parsed.start).total_seconds())
    chunks: list[list[Any]] = []
    held = 0.0
    for config in configs:
        rows = seconds / config.get_interval().seconds
        if with_detections:
            rows *= max(1, len(config.detectors or []))
        if not chunks or held + rows > _SCAN_MAX_ROWS:
            chunks.append([])
            held = 0.0
        chunks[-1].append(config)
        held += rows
    return chunks


def _event_episodes(
    project: ProjectHandle,
    window: str,
    selector: str,
    spans: dict[str, tuple[datetime, datetime, int]] | None = None,
) -> tuple[list[Any], list[Any], int]:
    """Every in-scope (and selected) enabled metric's episodes over *window*.

    *spans*, when given, is filled with each scanned metric's
    ``(window start, window end, interval seconds)``.

    The stored rows are read and turned into episodes one part of the project at a
    time (:func:`_read_chunks`), so the memory a scan takes doesn't grow with the
    number of metrics; only the episodes are kept.
    """
    project.require_internal()
    _require_window(window)
    try:
        matched = select_metrics(selector, project.project_root)
    except ValueError as exc:
        raise InvalidRequestError(f"Error in selector {selector!r}: {exc}") from exc
    chosen = {c.name for _p, c in matched if c.name in project.metric_names}
    configs = [config for _p, config in project.metrics]
    now = now_utc_naive()
    scan = [c for c in configs if c.name in chosen and c.enabled]
    episodes: list[Any] = []
    scanned = 0
    for chunk in _read_chunks(scan, window, now):
        found, read = _chunk_episodes(project, chunk, window, now, spans)
        episodes.extend(found)
        scanned += read
    return episodes, configs, scanned


def _chunk_episodes(
    project: ProjectHandle,
    scan: list[Any],
    window: str,
    now: datetime,
    spans: dict[str, tuple[datetime, datetime, int]] | None,
) -> tuple[list[Any], int]:
    """The episodes of the metrics in *scan* and how many of them had data.

    A function of its own so that its rows are freed before the next part is read.
    """
    from detectkit.control.events import metric_episodes  # noqa: PLC0415
    from detectkit.control.overview import (  # noqa: PLC0415
        _configured_detector_ids,
        _load_window_detections,
        _resolve_metric_window,
    )

    internal = project.require_internal()
    range_end = parse_window(window, now).end
    with project.lock:
        batched = _batched_window_reads(internal, scan, window, now)
    episodes: list[Any] = []
    scanned = 0
    for config in scan:
        interval = config.get_interval().seconds
        if batched is not None:
            read = batched.pop(config.name, None)
            if read is None:
                continue
            start, end, dp, rows = read
        else:
            with project.lock:
                start, end = _resolve_metric_window(internal, config.name, interval, window, now)
                if start is None or end is None:
                    continue
                to_exclusive = end + timedelta(seconds=interval)
                dp = internal.load_datapoints(config.name, start, to_exclusive)
                ids = _configured_detector_ids(config)
                rows = _load_window_detections(internal, config.name, ids, start, to_exclusive)
        scanned += 1
        if spans is not None:
            spans[config.name] = (start, end, interval)
        records = [record_from_row(r) for r in rows]
        value_at = {
            np.datetime64(t, "ms"): num_or_none(v)
            for t, v in zip(dp["timestamp"], dp["value"], strict=False)
        }
        replayed = replay_alert_events(
            config,
            internal,
            records,
            value_at,
            start,
            end,
            project.project_config.name,
            loading_delay_seconds=resolve_loading_delay_seconds(
                config.loading_delay, project.project_config.loading_delay
            ),
        )
        alert_times = [ev.timestamp for _cid, ev in replayed if ev.kind in ("anomaly", "no_data")]
        # Every enabled block's quorum, each over its own detector scope (issue #160):
        # a point counts when any block's rule holds, so an alert from a looser
        # second block still lands in an episode.
        blocks = [a for a in (config.alerting or []) if a.enabled]
        quorums = [
            (alert_detector_ids(config, b), b.min_detectors, b.direction) for b in blocks
        ] or [(None, 1, "any")]
        episodes.extend(
            metric_episodes(
                metric=config.name,
                interval_seconds=interval,
                records=records,
                timestamps=dp["timestamp"],
                values=np.array([num_or_none(v) for v in dp["value"]], dtype=object),
                alert_times=alert_times,
                # "still going" only when the range reaches the metric's newest point;
                # a range that ends in the past cuts its episodes there, it can't see on
                window_end=end if range_end is None or end < range_end else None,
                quorums=quorums,
            )
        )
    return episodes, scanned


def _batched_window_reads(
    internal: Any,
    configs: list[Any],
    window: str,
    now: datetime,
    with_detections: bool = True,
) -> dict[str, tuple[datetime, datetime, dict[str, Any], list[dict[str, Any]]]] | None:
    """These metrics' window datapoints and detections in three queries, not 2-3 per metric.

    Answers exactly what the per-metric path reads (``_resolve_metric_window``, then
    ``load_datapoints`` / ``_load_window_detections`` over ``[start, end + interval)``,
    the current config's detector ids only): ``{metric: (start, end, datapoints,
    detection rows)}``, a metric with no datapoints left out. On a remote state
    database the per-metric round trips were most of an incidents page's wait.
    ``None`` for ``all`` (each metric's own lookback): the caller then reads per metric.
    Callers pass one part of the project at a time (:func:`_read_chunks`). ``with_detections=False`` skips the detections read (the
    rows come back empty), for a read that needs only the values.
    """
    from detectkit.control.overview import _configured_detector_ids  # noqa: PLC0415

    parsed = parse_window(window, now)
    if parsed.start is None or not configs:
        return None
    if not all(
        hasattr(internal, attr)
        for attr in (
            "get_last_datapoint_timestamps",
            "load_datapoint_values",
            "load_detections_many",
        )
    ):
        return None  # a manager without the batched reads (a test stub): per metric
    start = parsed.start
    lasts = internal.get_last_datapoint_timestamps([c.name for c in configs])
    spans: dict[str, tuple[datetime, datetime]] = {}
    for config in configs:
        last = lasts.get(config.name)
        if last is None:
            continue
        end = last if parsed.end is None else min(last, parsed.end)
        spans[config.name] = (end, end + timedelta(seconds=config.get_interval().seconds))
    if not spans:
        return {}
    names = list(spans)
    upper = max(to_exclusive for _end, to_exclusive in spans.values())
    ids_of = (
        {c.name: _configured_detector_ids(c) for c in configs if c.name in spans}
        if with_detections
        else {name: [] for name in spans}
    )
    # One id list for the whole read, unless some metric's ids can't be derived
    # (then that metric reads every id, like the per-metric fallback).
    union = (
        None
        if any(not ids for ids in ids_of.values())
        else sorted({i for v in ids_of.values() for i in v})
    )
    points = internal.load_datapoint_values(names, start, upper)
    detections = (
        internal.load_detections_many(names, union, start, upper) if with_detections else {}
    )
    out: dict[str, tuple[datetime, datetime, dict[str, Any], list[dict[str, Any]]]] = {}
    for name, (end, to_exclusive) in spans.items():
        dp = points[name]
        keep = dp["timestamp"] < np.datetime64(to_exclusive, "ms")
        ids = set(ids_of[name])
        rows = [
            r
            for r in detections.get(name, [])
            if r["timestamp"] < to_exclusive and (not ids or r["detector_id"] in ids)
        ]
        out[name] = (
            start,
            end,
            {"timestamp": dp["timestamp"][keep], "value": dp["value"][keep]},
            rows,
        )
    return out


# The project-wide events scan behind the Incidents page and every metric page's
# "part of anomaly events" line, kept briefly so clicking from metric to metric
# doesn't rescan the project each time. Keyed by the handle, the metric configs
# (a saved edit replaces the config object), the window and the selector.
_EVENTS_TTL_SECONDS = 60.0
_EVENTS_CACHE_MAX = 32
_events_cache: dict[tuple[Any, ...], tuple[float, tuple[list[Any], int]]] = {}
_events_cache_lock = threading.Lock()


def _stamps(project: ProjectHandle) -> dict[str, str]:
    """Each metric's last pipeline activity, shared and re-read at most every 15 s."""
    internal = project.internal
    if internal is None or not callable(getattr(internal, "get_metric_activity", None)):
        return {}

    def read() -> dict[str, Any]:
        with project.lock:
            stamps = internal.get_metric_activity()
        return stamps if isinstance(stamps, dict) else {}

    return project.memo.activity(read)


def _shared(
    project: ProjectHandle, key: tuple[Any, ...], names: list[str] | None, compute: Any
) -> Any:
    """``compute()``, shared by every viewer until a run touches ``names`` (all: None)."""
    return project.memo.get(key, _stamps(project), names, compute)


def _anomaly_events(project: ProjectHandle, window: str, selector: str) -> tuple[list[Any], int]:
    configs = tuple(id(config) for _p, config in project.metrics)
    shared = _shared(
        project,
        ("events", configs, window, selector),
        None,
        lambda: _anomaly_events_ttl(project, window, selector),
    )
    return shared  # type: ignore[no-any-return]


def _anomaly_events_ttl(
    project: ProjectHandle, window: str, selector: str
) -> tuple[list[Any], int]:
    key = (
        id(project),
        tuple(id(config) for _p, config in project.metrics),
        window,
        selector,
    )
    now = time.monotonic()
    with _events_cache_lock:
        hit = _events_cache.get(key)
        if hit is not None and now - hit[0] < _EVENTS_TTL_SECONDS:
            return hit[1]
    result = _scan_anomaly_events(project, window, selector)
    with _events_cache_lock:
        if len(_events_cache) >= _EVENTS_CACHE_MAX:
            for stale in sorted(_events_cache, key=lambda k: _events_cache[k][0])[
                : len(_events_cache) - _EVENTS_CACHE_MAX + 1
            ]:
                del _events_cache[stale]
        _events_cache[key] = (now, result)
    return result


def clear_events_cache() -> None:
    """Forget every cached events scan (tests; a forced refresh)."""
    with _events_cache_lock:
        _events_cache.clear()
        _series_cache.clear()


def _scan_anomaly_events(
    project: ProjectHandle, window: str, selector: str
) -> tuple[list[Any], int]:
    from detectkit.config.lineage import structural_relations  # noqa: PLC0415
    from detectkit.control.events import build_events  # noqa: PLC0415
    from detectkit.control.relations import relation_pairs, scope_peers  # noqa: PLC0415

    episodes, configs, scanned = _event_episodes(project, window, selector)
    pairs = relation_pairs(project, configs)
    roles = {
        c.name: {r["metric"]: r["relation"] for r in structural_relations(c.name, configs)}
        for c in configs
    }
    totals = {
        c.name
        for c in configs
        if c.lineage is not None and c.lineage.measure is not None and not c.lineage.slice
    }
    same_scope = (
        scope_peers(project, configs) if project.project_config.correlation.scope_tags else None
    )
    return build_events(episodes, pairs, roles, totals, same_scope), scanned


def _group_records(project: ProjectHandle) -> list[dict[str, Any]]:
    """Stored alert groups (RFC 0002 phase 4b), ``[]`` without grouping or state."""
    internal = project.internal
    if internal is None:
        return []
    try:
        with project.lock:
            return internal.list_incident_records()
    except Exception:  # a marker is never worth failing the events read
        return []


def _mark_groups(base: dict[str, Any], event: Any, groups: list[dict[str, Any]]) -> None:
    """Add ``alert_groups`` when the event was delivered as an alert group (phase 4c)."""
    if not groups:
        return
    # An open event's last point precedes the alert sent about it (the run comes
    # after the data), so it lasts until now for this match.
    end = now_utc_naive() if event.open else event.end
    ids = groups_for_event(groups, {m["metric"] for m in event.members}, event.start, end)
    if ids:
        base["alert_groups"] = ids


def _event_public(event: Any, *, full: bool) -> dict[str, Any]:
    def member(m: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in m.items() if k not in ("start", "end")}
        out["start"], out["end"] = to_iso(m["start"]), to_iso(m["end"])
        for key in ("deviation", "share_of_headline_deviation"):
            if key in out:
                out[key] = num_or_none(out[key])
        return out

    base: dict[str, Any] = {
        "id": event.id,
        "start": to_iso(event.start),
        "end": to_iso(event.end),
        "open": event.open,
        "headline": event.headline,
        "metric_count": len({m["metric"] for m in event.members}),
        "alerted": any(m["alerted"] for m in event.members),
    }
    if not full:
        base["members"] = [
            {
                **{k: m[k] for k in ("metric", "role", "kind", "alerted", "direction")},
                "deviation": num_or_none(m.get("deviation")),
            }
            for m in event.members
        ]
        base["also_anomalous"] = sorted({n["metric"] for n in event.also_anomalous})
        return base
    base["members"] = [member(m) for m in event.members]
    base["edges"] = event.edges
    base["also_anomalous"] = [
        {**n, "start": to_iso(n["start"]), "end": to_iso(n["end"])} for n in event.also_anomalous
    ]
    return base


def _with_groups(event: Any, groups: list[dict[str, Any]], *, full: bool) -> dict[str, Any]:
    out = _event_public(event, full=full)
    _mark_groups(out, event, groups)
    return out


def list_anomaly_events(
    project: ProjectHandle,
    window: str = "7d",
    selector: str = "*",
    limit: int = _EVENTS_DEFAULT_LIMIT,
    multi_metric: bool = False,
    include_unalerted: bool = False,
) -> dict[str, Any]:
    events, scanned = _anomaly_events(project, window, selector)
    unalerted_hidden = 0
    if not include_unalerted:
        # An event no member alerted on is a blip the alert rule already judged
        # too small; its episodes still joined the grouping above.
        kept = [e for e in events if any(m["alerted"] for m in e.members)]
        unalerted_hidden = len(events) - len(kept)
        events = kept
    if multi_metric:
        events = [e for e in events if len({m["metric"] for m in e.members}) > 1]
    effective = clamp_limit(limit, default=_EVENTS_DEFAULT_LIMIT, hard_cap=_EVENTS_HARD_CAP)
    groups = _group_records(project)
    return {
        "window": window,
        "selector": selector,
        "metrics_scanned": scanned,
        "events_total": len(events),
        # blips left out by include_unalerted=False, so a page can offer "show N"
        "unalerted_hidden": unalerted_hidden,
        "returned": min(len(events), effective),
        "events": [_with_groups(e, groups, full=False) for e in events[:effective]],
    }


def get_anomaly_event(project: ProjectHandle, event_id: str, window: str = "7d") -> dict[str, Any]:
    events, _scanned = _anomaly_events(project, window, "*")
    for event in events:
        if event.id == event_id:
            return {"window": window, **_with_groups(event, _group_records(project), full=True)}
    raise NotFoundError(
        f"no anomaly event {event_id!r} in window {window!r}. An id depends on the "
        "event's start and members, so list_anomaly_events with the same window again."
    )


def learn_project_links(project: ProjectHandle, window: str = "30d") -> dict[str, Any]:
    """Learn co-anomaly links over *window* (RFC 0002 phase 3a); writes nothing.

    Returns ``{"links": [Link, …], "metrics_scanned": n, "pairs_skipped_lineage": k}``.
    """
    from detectkit.config.lineage import structural_relations  # noqa: PLC0415
    from detectkit.control.links import learn_links  # noqa: PLC0415
    from detectkit.control.relations import scope_peers  # noqa: PLC0415

    spans: dict[str, tuple[datetime, datetime, int]] = {}
    episodes, configs, scanned = _event_episodes(project, window, "*", spans)
    family = {
        frozenset({c.name, r["metric"]})
        for c in configs
        for r in structural_relations(c.name, configs)
    }
    same_scope = scope_peers(project, configs)
    min_points: dict[str, int] = {}
    for config in configs:
        streaks = [a.consecutive_anomalies for a in (config.alerting or []) if a.enabled]
        min_points[config.name] = min(streaks) if streaks else 1
    links = learn_links(
        episodes,
        spans,
        min_points,
        lambda a, b: frozenset({a, b}) in family or not same_scope(a, b),
    )
    return {"links": links, "metrics_scanned": scanned, "lineage_pairs_skipped": len(family)}


def lint_project_derived(
    project: ProjectHandle, window: str = "30d", only: str | None = None
) -> dict[str, Any]:
    """The "looks derived" lint over *window* (RFC 0002 phase 3b); writes nothing.

    Compares every pair of enabled in-scope metrics that share a correlation scope,
    have no lineage relation and aren't listed in ``correlation.independent``
    (*only*: just the pairs involving that metric). Returns ``{"pairs":
    [DerivedPair, …], "metrics_scanned": n, "pairs_compared": k,
    "stale_confirmations": [[a, b], …]}`` — the last lists ``independent`` entries
    naming a metric the project doesn't define.
    """
    from detectkit.config.lineage import structural_relations  # noqa: PLC0415
    from detectkit.control.derived import lint_derived  # noqa: PLC0415
    from detectkit.control.relations import scope_peers  # noqa: PLC0415

    internal = project.require_internal()
    _require_window(window)
    configs = [config for _p, config in project.metrics]
    names = {c.name for c in configs}
    same_scope = scope_peers(project, configs)
    if only is not None:
        project.require_metric(only)
    wanted = [
        c
        for c in configs
        if c.enabled and (only is None or c.name == only or same_scope(only, c.name))
    ]
    family = {
        frozenset({c.name, r["metric"]})
        for c in configs
        for r in structural_relations(c.name, configs)
    }
    correlation = project.project_config.correlation
    confirmed = correlation.independent_pairs()
    loaded = _derived_series(project, internal, wanted, window)
    series = {c.name: loaded[c.name] for c in wanted if c.name in loaded}
    pairs, compared = lint_derived(
        series,
        lambda a, b: frozenset({a, b}) in family
        or frozenset({a, b}) in confirmed
        or not same_scope(a, b),
        only=only,
    )
    stale = [entry for entry in correlation.independent if not set(entry) <= names]
    return {
        "pairs": pairs,
        "metrics_scanned": len(series),
        "pairs_compared": compared,
        "stale_confirmations": stale,
    }


_SERIES_TTL_SECONDS = 300.0
_series_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


def _derived_series(
    project: ProjectHandle, internal: Any, configs: list[Any], window: str
) -> dict[str, Any]:
    """Each metric's stored values over *window* as lint ``Series``, cached a few minutes.

    The lint compares long windows (30 days for every metric page's related strip), so
    the read is batched (:func:`_batched_window_reads`, values only) and kept for
    :data:`_SERIES_TTL_SECONDS`: opening metric after metric reuses it.
    """
    from detectkit.control.derived import Series  # noqa: PLC0415
    from detectkit.control.overview import _resolve_metric_window  # noqa: PLC0415

    key = (id(project), tuple(sorted((c.name, id(c)) for c in configs)), window)
    stamp = time.monotonic()
    with _events_cache_lock:
        hit = _series_cache.get(key)
        if hit is not None and stamp - hit[0] < _SERIES_TTL_SECONDS:
            return hit[1]
    now = now_utc_naive()
    reads: dict[str, tuple[Any, Any, dict[str, Any]]] = {}
    for chunk in _read_chunks(configs, window, now, with_detections=False):
        with project.lock:
            batched = _batched_window_reads(internal, chunk, window, now, with_detections=False)
            if batched is not None:
                reads.update({n: (s, e, dp) for n, (s, e, dp, _rows) in batched.items()})
                continue
            for config in chunk:
                interval = config.get_interval().seconds
                start, end = _resolve_metric_window(internal, config.name, interval, window, now)
                if start is None or end is None:
                    continue
                to = end + timedelta(seconds=interval)
                reads[config.name] = (start, end, internal.load_datapoints(config.name, start, to))
    out: dict[str, Any] = {}
    for config in configs:
        if config.name not in reads:
            continue
        dp = reads[config.name][2]
        ts = np.asarray(dp["timestamp"]).astype("datetime64[s]").astype(np.int64)
        values = np.array([num_or_none(v) for v in dp["value"]], dtype=float)
        out[config.name] = Series(ts=ts, values=values, interval=config.get_interval().seconds)
    with _events_cache_lock:
        for stale in [
            k for k, (t, _v) in _series_cache.items() if stamp - t >= _SERIES_TTL_SECONDS
        ]:
            del _series_cache[stale]
        _series_cache[key] = (stamp, out)
    return out


def _derived_for(project: ProjectHandle, name: str) -> list[dict[str, Any]]:
    """*name*'s "looks derived" flags over the last 30 days (``[]`` without state)."""
    if not project.refresh_ready():
        return []
    out = []
    for pair in lint_project_derived(project, "30d", only=name)["pairs"]:
        mine_larger = pair.larger == name
        if "contained" in pair.reasons:
            role = "part" if mine_larger else "whole"
        else:
            role = "moves_together"
        out.append(
            {
                "metric": pair.smaller if mine_larger else pair.larger,
                # part: the other looks like a slice of this metric; whole: the reverse
                "role": role,
                **pair.evidence(),
            }
        )
    return sorted(out, key=lambda x: x["metric"])


def metric_report_events(project: ProjectHandle, name: str, window: str) -> list[dict[str, Any]]:
    """The anomaly events *name* took part in with other metrics, shaped for its report.

    Only events the listing would show (a member alerted) that involve another
    metric — as a member or as an ``also_anomalous`` neighbour; a metric alone
    is already told by the report's own alerts. Timestamps are ms epoch, the
    report payload's unit. Newest first.
    """
    events, _scanned = _anomaly_events(project, window, "*")
    out: list[dict[str, Any]] = []
    for event in events:
        mine = [m for m in event.members if m["metric"] == name]
        if not mine or not any(m["alerted"] for m in event.members):
            continue
        others = []
        seen: set[str] = {name}
        for m in event.members:
            if m["metric"] in seen:
                continue
            seen.add(m["metric"])
            others.append({"metric": m["metric"], "role": m["role"], "alerted": m["alerted"]})
        also = sorted({n["metric"] for n in event.also_anomalous})
        if not others and not also:
            continue
        me = mine[0]
        out.append(
            {
                "id": event.id,
                "start": _ms(event.start),
                "end": _ms(event.end),
                "open": event.open,
                "headline": event.headline,
                "role": me["role"],
                "deviation": num_or_none(me.get("deviation")),
                "share_of_headline_deviation": num_or_none(me.get("share_of_headline_deviation")),
                "with": others,
                "also_anomalous": also,
            }
        )
    return out


def metric_activity(project: ProjectHandle) -> dict[str, Any]:
    """When the pipeline last touched each in-scope metric: ``{"activity": {name: ISO}}``.

    Every ``dtk run`` takes and releases a lock row per metric in ``_dtk_tasks``, so a
    metric's stamp moves exactly when its stored data may have changed. A page polls
    this (one ``GROUP BY``) and reloads only what moved, instead of re-reading every
    metric on a timer. Empty without readable state.
    """
    if not project.refresh_ready() or project.internal is None:
        return {"activity": {}}
    try:
        with project.lock:
            stamps = project.internal.get_metric_activity()
    except Exception:  # noqa: BLE001 - a missing table or a hiccup: nothing to report
        return {"activity": {}}
    names = project.metric_names
    return {
        "activity": {
            name: ts.strftime("%Y-%m-%dT%H:%M:%SZ")
            for name, ts in sorted(stamps.items())
            if name in names
        }
    }


def get_server_info(project: ProjectHandle) -> dict[str, Any]:
    profiles = project.profiles_config
    profile = profiles.get_profile(project.profile_name) if profiles is not None else None
    return {
        "detectkit_version": __version__,
        "project_name": project.project_config.name,
        "project_open": True,
        "project_root": str(project.project_root),
        "profile_name": project.profile_name
        or (profiles.default_profile if profiles is not None else None),
        "backend_type": profile.type if profile is not None else None,
        "selector": project.selector,
        "metric_count": len(project.metric_names),
        "tables_ready": project.refresh_ready(),
        "read_only": True,
    }


# ===========================================================================
# Cockpit reads (the ``dtk ui`` page shapes)
# ===========================================================================


def _unknown_metric(name: str) -> NotFoundError:
    return NotFoundError(f"unknown metric: {name}")


def _find_or_404(project: ProjectHandle, name: str) -> MetricEntry:
    entry = project.find_metric(name)
    if entry is None:
        raise _unknown_metric(name)
    return entry


def metric_entries(project: ProjectHandle) -> list[dict[str, Any]]:
    """The cockpit's metric list: one entry per in-scope metric, in stored order.

    Shared by the page's boot payload, ``GET /api/metrics`` and every metric-file
    action's reply, so the page re-syncs its list in the same round trip.
    """
    metrics_dir = project.project_root / "metrics"
    entries = []
    for path, config in project.metrics:
        dir_str, file_str = resolve_metric_location(path, project.project_root, metrics_dir)
        entries.append(
            {
                "name": config.name,
                "dir": dir_str,
                "file": file_str,
                "tags": list(config.tags) if config.tags else [],
                "interval_seconds": config.get_interval().seconds,
                "enabled": config.enabled,
                "description": config.description,
                "measure": config.lineage.measure if config.lineage is not None else None,
                # How it is watched, in words (RFC 0004): the Overview's "Watched by"
                # column and the metric page header read this one describer.
                "watch": describe_metric(
                    config,
                    resolve_loading_delay_seconds(
                        config.loading_delay, project.project_config.loading_delay
                    ),
                ),
            }
        )
    return entries


def overview(project: ProjectHandle, window: str) -> dict[str, Any]:
    """Every in-scope metric's overview row in one payload (kept for programmatic use)."""
    _require_window(window)
    internal = project.require_internal()
    with project.lock:
        return build_overview_payload(
            project_config=project.project_config,
            project_root=project.project_root,
            metrics=project.metrics,
            internal=internal,
            window_preset=window,
        )


def metric_stats(project: ProjectHandle, name: str, window: str) -> dict[str, Any]:
    """One metric's overview row — the unit the cockpit page loads incrementally.

    Small per-metric requests keep every exchange short, and a failing metric
    degrades to its row's ``error`` field without sinking the rest.
    """
    metric_path, config = _find_or_404(project, name)
    _require_window(window)
    internal = project.require_internal()

    def build() -> dict[str, Any]:
        with project.lock:
            return build_metric_row(
                project_config=project.project_config,
                project_root=project.project_root,
                metric_path=metric_path,
                config=config,
                internal=internal,
                window_preset=window,
            )

    row = _shared(project, ("stats", name, id(config), window), [name], build)
    return dict(row)


def report_window(window: str) -> tuple[datetime | None, datetime | None]:
    """Map a window to ``build_report_payload``'s ``(start, end)``.

    ``end`` is ``None`` while the range ends now (the builder resolves it to the last
    datapoint) and the range's end otherwise; ``"all"`` also leaves ``start`` at
    ``None`` so the builder falls back to its own default recent-points window (the
    report is a detail view, not the overview's bounded-history stats).
    """
    try:
        parsed = parse_window(window, now_utc_naive())
    except WindowError as exc:
        raise InvalidRequestError(str(exc)) from exc
    return parsed.start, parsed.end


def metric_report_html(project: ProjectHandle, name: str, window: str) -> str:
    """The metric's self-contained HTML report — the same one ``dtk run --report`` writes."""
    return render_report_html(metric_report_payload(project, name, window))


def metric_report_payload(
    project: ProjectHandle, name: str, window: str, events: bool = True
) -> dict[str, Any]:
    """The report's data as JSON: what the metric page's chart mounts (RFC 0004).

    The same payload :func:`metric_report_html` inlines, so the page's chart and the
    ``dtk run --report`` file are one renderer over one builder. ``events=False``
    leaves out the "part of anomaly events" line, which scans the whole project: the
    metric page draws the chart first and asks :func:`metric_report_events_payload`
    for that line afterwards.
    """
    _path, config = _find_or_404(project, name)
    start, end = report_window(window)
    internal = project.require_internal()
    return _shared(  # type: ignore[no-any-return]
        project,
        ("report", name, id(config), window, events),
        None if events else [name],
        lambda: _build_report_payload(project, name, config, internal, window, start, end, events),
    )


def _build_report_payload(
    project: ProjectHandle,
    name: str,
    config: Any,
    internal: Any,
    window: str,
    start: datetime | None,
    end: datetime | None,
    events: bool,
) -> dict[str, Any]:
    with project.lock:
        payload = build_report_payload(
            metric_config=config,
            internal=internal,
            start=start,
            end=end,
            project_name=project.project_config.name,
            generated_at=now_utc_naive().strftime("%Y-%m-%d %H:%M UTC"),
            project_loading_delay=project.project_config.loading_delay,
        )
    period = payload.get("period") or {}
    if events and period.get("end"):
        try:
            events = metric_report_events(project, name, window)
        except Exception:  # noqa: BLE001 - the report never fails over its events line
            events = []
        events = [e for e in events if e["end"] >= period["start"] and e["start"] <= period["end"]]
        if events:
            payload["events"] = events
    # JSON-safe for every door (NaN → null, numpy → plain): the report's own serializer
    return json.loads(json_dumps_sorted(payload))


def metric_report_events_payload(project: ProjectHandle, name: str, window: str) -> dict[str, Any]:
    """``{"events": [...]}``: the report's "part of anomaly events" line on its own.

    What :func:`metric_report_payload` adds as ``events`` (ms epoch, newest first),
    for a page that drew the chart without it; the page keeps the ones inside the
    period it shows. Never fails over a scan error: no line is an empty list.
    """
    _find_or_404(project, name)
    try:
        return {"events": metric_report_events(project, name, window)}
    except Exception:  # noqa: BLE001 - the line is never worth an error
        return {"events": []}


def metric_history(project: ProjectHandle, name: str) -> dict[str, Any]:
    """What happened to one metric's config and runs, newest first (the History tab).

    - ``versions``: the archived files under ``metrics/.history/<metric>/`` (every
      ``dtk tune`` Apply and ``dtk ui`` edit or delete archives the file it replaced);
    - ``labels``: the versioned ``incidents/<metric>/`` files;
    - ``autotune``: the recorded ``dtk autotune`` runs (empty without state);
    - ``last_run``: when the pipeline last touched the metric (``_dtk_tasks``).
    """
    _path, config = _find_or_404(project, name)
    root = project.project_root

    def files(folder: Path) -> list[dict[str, Any]]:
        if not folder.is_dir():
            return []
        out = []
        for f in folder.iterdir():
            if not f.is_file() or f.suffix not in (".yml", ".yaml"):
                continue
            stat = f.stat()
            out.append(
                {
                    "file": f.relative_to(root).as_posix(),
                    "name": f.name,
                    "kind": "deleted" if f.stem.endswith("-deleted") else "version",
                    "modified_at": to_iso(
                        datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).replace(tzinfo=None)
                    ),
                    "bytes": stat.st_size,
                }
            )
        return sorted(out, key=lambda e: (e["modified_at"] or "", e["name"]), reverse=True)

    autotune: list[dict[str, Any]] = []
    last_run: str | None = None
    if project.internal is not None:
        try:
            autotune = get_autotune_history(project, name, limit=20)["runs"]
        except Exception:  # noqa: BLE001 - no runs table yet reads as "no runs"
            autotune = []
        try:
            with project.lock:
                activity = project.internal.get_metric_activity()
            last_run = to_iso(activity.get(name))
        except Exception:  # noqa: BLE001 - a missing tasks table reads as "never ran"
            last_run = None
    return {
        "metric": config.name,
        "versions": files(root / "metrics" / ".history" / config.name),
        "labels": files(root / "incidents" / config.name),
        "autotune": autotune,
        "last_run": last_run,
    }


def metric_history_file(project: ProjectHandle, name: str, file: str) -> dict[str, Any]:
    """One archived version or labels file's text, for the History tab's viewer.

    Only files under the metric's own ``metrics/.history/<metric>/`` or
    ``incidents/<metric>/`` folders are served; anything else is a 404.
    """
    _path, config = _find_or_404(project, name)
    root = project.project_root.resolve()
    allowed = [
        (root / "metrics" / ".history" / config.name).resolve(),
        (root / "incidents" / config.name).resolve(),
    ]
    target = (root / file).resolve()
    if not any(target.parent == folder for folder in allowed) or not target.is_file():
        raise NotFoundError(f"no history file {file!r} for metric {name!r}")
    return {"metric": config.name, "file": file, "text": target.read_text(encoding="utf-8")}


def event_deviation(project: ProjectHandle, event_id: str, window: str = "7d") -> dict[str, Any]:
    """How far each member of one incident moved, over time (the incident page's chart).

    For every member: ``[t_ms, gap]`` points where ``gap`` is ``(value − expected) /
    |expected|`` and *expected* is the centre of the metric's first configured band at
    that point (``null`` where either is missing), from a little before the incident
    to a little after it (or to now while it is open). ``alerts`` are the instants an
    alert went out for a member, from the same replay the pipeline uses.
    """
    from detectkit.control.overview import (  # noqa: PLC0415
        _configured_detector_ids,
        _load_window_detections,
    )

    event = get_anomaly_event(project, event_id, window)
    internal = project.require_internal()
    start = datetime.fromisoformat(event["start"].replace("Z", ""))
    end = datetime.fromisoformat(event["end"].replace("Z", ""))
    configs = {c.name: c for _p, c in project.metrics}
    intervals = [
        configs[m["metric"]].get_interval().seconds
        for m in event["members"]
        if m["metric"] in configs
    ] or [3600]
    span = max((end - start).total_seconds(), 0.0)
    pad = timedelta(seconds=max(3 * span, 24 * max(intervals)))
    lo = start - pad
    hi = (end + pad) if not event["open"] else now_utc_naive()
    members: list[dict[str, Any]] = []
    alerts: list[int] = []
    for m in event["members"]:
        config = configs.get(m["metric"])
        if config is None:
            continue
        interval = config.get_interval().seconds
        to_exclusive = hi + timedelta(seconds=interval)
        with project.lock:
            dp = internal.load_datapoints(config.name, lo, to_exclusive)
            ids = _configured_detector_ids(config)
            rows = _load_window_detections(internal, config.name, ids, lo, to_exclusive)
        records = [record_from_row(r) for r in rows]
        first_id = ids[0] if ids else None
        center_at: dict[Any, float] = {}
        for r in records:
            if first_id is not None and getattr(r, "detector_id", None) != first_id:
                continue
            if r.confidence_lower is None or r.confidence_upper is None:
                continue
            key = np.datetime64(r.timestamp, "ms")
            if key not in center_at:
                center_at[key] = (float(r.confidence_lower) + float(r.confidence_upper)) / 2
        points: list[list[Any]] = []
        for t, v in zip(dp["timestamp"], dp["value"], strict=False):
            key = np.datetime64(t, "ms")
            value = num_or_none(v)
            center = center_at.get(key)
            gap = None
            if value is not None and center:
                gap = (value - center) / abs(center)
            points.append([int(key.astype("int64")), num_or_none(gap)])
        value_at = {
            np.datetime64(t, "ms"): num_or_none(v)
            for t, v in zip(dp["timestamp"], dp["value"], strict=False)
        }
        try:
            replayed = replay_alert_events(
                config,
                internal,
                records,
                value_at,
                lo,
                hi,
                project.project_config.name,
                loading_delay_seconds=resolve_loading_delay_seconds(
                    config.loading_delay, project.project_config.loading_delay
                ),
            )
            floor = np.datetime64(start - timedelta(seconds=interval), "ms")
            for _cid, ev in replayed:
                ts = np.datetime64(ev.timestamp, "ms")
                if ev.kind == "anomaly" and ts >= floor:
                    alerts.append(int(ts.astype("int64")))
        except Exception:  # noqa: BLE001 - the marker is a hint; the lines still draw
            pass
        members.append(
            {
                "metric": config.name,
                "role": m["role"],
                "kind": m["kind"],
                "start": m["start"],
                "end": m["end"],
                "deviation": m.get("deviation"),
                "interval_seconds": interval,
                "points": points,
            }
        )
    return {
        "id": event["id"],
        "from": to_iso(lo),
        "to": to_iso(hi),
        "start": event["start"],
        "end": event["end"],
        "open": event["open"],
        "members": members,
        "alerts": sorted(set(alerts)),
    }


def metric_source(project: ProjectHandle, name: str) -> dict[str, Any]:
    """The raw YAML text of one metric's file, for the editor, plus its Builder seed.

    Read without the handle's lock: every metric-file write replaces the file
    atomically (``metric_io.write_text_atomic``), so a read sees the old text or the
    new one, and it never waits behind a long database read. ``digest`` is the
    optimistic-concurrency token
    the editor echoes back on save. ``data`` / ``parse_error`` seed the Builder
    tab: a live metric normally validates (``data`` = its parsed mapping); a
    file hand-edited into a broken state gets ``data: None`` plus the message,
    so the editor opens on the YAML tab instead of failing.
    """
    from detectkit.control.drafts import parse_metric_source

    entry = _find_or_404(project, name)
    mpath = project.abs_path(entry[0])
    text = mpath.read_text(encoding="utf-8")
    dir_str, file_str = resolve_metric_location(
        mpath, project.project_root, project.project_root / "metrics"
    )
    data, parse_error = parse_metric_source(text)
    return {
        "name": name,
        "dir": dir_str,
        "file": file_str,
        "text": text,
        "digest": text_digest(text),
        "data": data,
        "parse_error": parse_error,
        "query_file_text": _query_file_text(project, data),
    }


_QUERY_FILE_MAX_BYTES = 256 * 1024


def _query_file_text(project: ProjectHandle, data: dict[str, Any] | None) -> str | None:
    """The SQL a metric's ``query_file`` points at, for the read-only Settings form.

    ``None`` when the metric has an inline query, the file is missing or too large, or
    the path leaves the project directory (a reader sees only project files).
    """
    rel = data.get("query_file") if isinstance(data, dict) else None
    if not isinstance(rel, str) or not rel.strip():
        return None
    root = Path(project.project_root).resolve()
    try:
        path = (root / rel).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            return None
        if path.stat().st_size > _QUERY_FILE_MAX_BYTES:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def clean_preview(project: ProjectHandle, jobs: JobManager, name: str) -> dict[str, Any]:
    """What ``dtk clean --select <name>`` would delete — the dry-run, as JSON.

    Diffs the stored ``detector_id``s / ``alert_config_id``s against the ids the
    CURRENT config produces (the derivation the detect step and ``dtk clean``
    use), so a confirm step can show exact counts. The delete itself is the
    ``clean`` action, which runs the real CLI.
    """
    _path, config = _find_or_404(project, name)
    # A live tuner can Apply mid-flow (rewriting the YAML on disk while the
    # handle keeps its startup snapshot), so the preview would diff against a
    # config the executed `dtk clean` — which re-reads disk — no longer sees.
    if jobs.running_tune_for(name) is not None:
        raise ConflictError(f"a tuner for {name} is running — close it before cleaning")
    internal = project.require_internal()
    # Derive STRICTLY (no fall-back-to-[] like the overview): presenting an
    # underivable config as "every stored row is stale" would offer a full
    # wipe by mistake — the factory's error is the safe answer.
    valid_ids = {DetectorFactory.detector_id_for_config(dc) for dc in config.detectors or []}
    valid_alerts = {make_alert_config_id(c) for c in (config.alerting or [])}
    with project.lock:
        stored_ids = internal.list_detector_ids(name)
        stored_alerts = internal.list_alert_config_ids(name)
    stale_detectors = [
        {"detector_id": det_id, "rows": count}
        for det_id, count in sorted(stored_ids.items())
        if det_id not in valid_ids
    ]
    stale_alerts = sorted(a for a in stored_alerts if a not in valid_alerts)
    # Mirror the CLI dry-run's loud flag: an empty valid set usually means a
    # config mid-edit, not an intent to wipe the metric's whole history.
    warnings = []
    if stale_detectors and not valid_ids:
        warnings.append("config defines no detectors — ALL stored detections would be removed")
    if stale_alerts and not valid_alerts:
        warnings.append("config defines no alerting — ALL alert states would be removed")
    return {
        "name": name,
        "stale_detectors": stale_detectors,
        "stale_alert_states": stale_alerts,
        "configured_detectors": len(valid_ids),
        "warnings": warnings,
    }

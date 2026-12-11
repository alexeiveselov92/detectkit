"""The tune cockpit inside the metric page (RFC 0004 phase 3).

``dtk ui`` used to spawn a ``dtk tune`` process per metric and open it in a new tab.
The metric page now mounts the same cockpit (the committed ``tune.js`` renderer,
bundled into ``ui.js``) in its *Tune* tab, so ``dtk ui`` serves the cockpit's data
and its three buttons itself, through these functions:

- :func:`tune_payload` — the same payload ``dtk tune`` bakes
  (:func:`~detectkit.tuning.build_tune_payload`, seeded with the newest
  ``incidents/<metric>/`` labels), with the button URLs the door passes;
- :func:`apply_tuned` — **Apply**: the same validate → archive → re-emit write as
  ``dtk tune``'s ``POST /apply`` (``apply_tuned_config``), then the handle's config
  is refreshed. Unlike ``dtk tune`` nothing shuts down: the page keeps tuning;
- :func:`save_labels` — **Save incidents**: a new versioned labels file;
- :func:`run_autotune` — **Run autotune**: the advisory server-side search, as
  ``dtk tune``'s ``POST /autotune`` (nothing persisted).

Every write runs under the handle's lock and emits an action event, like the other
metric-file actions.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from detectkit.control.actions import ActionEvent
from detectkit.control.actor import Actor
from detectkit.control.errors import InvalidRequestError, NotReadyError
from detectkit.control.project import ProjectHandle


def label_seeds(project_root: Any, metric: str, interval_seconds: int) -> dict[str, Any]:
    """The newest ``incidents/<metric>/`` labels, as ``dtk tune`` seeds them (best effort)."""
    from detectkit.autotune.labels import (  # noqa: PLC0415
        load_alert_reviews,
        load_capture_windows,
        load_incidents_for_display,
        newest_labels_file,
    )

    newest = newest_labels_file(project_root / "incidents" / metric)
    if newest is None:
        return {}
    kw = {"interval_seconds": interval_seconds, "metric_name": metric}
    try:
        return {
            "incidents": load_incidents_for_display(newest, **kw),
            "capture_windows": load_capture_windows(newest, **kw),
            "alert_reviews": load_alert_reviews(newest, **kw),
        }
    except Exception:  # noqa: BLE001 - a bad labels file just seeds nothing
        return {}


def tune_payload(
    project: ProjectHandle,
    name: str,
    *,
    save_url: str | None,
    labels_save_url: str | None,
    autotune_url: str | None,
) -> dict[str, Any]:
    """The cockpit's payload for *name*, posting to the given URLs (``None`` = preview)."""
    from detectkit.tuning import build_tune_payload  # noqa: PLC0415

    _path, config = project.require_metric(name)
    internal = project.require_internal()
    budget = config.false_alert_budget
    if budget is None:
        budget = getattr(project.project_config, "false_alert_budget", None)
    seeds = label_seeds(project.project_root, config.name, config.get_interval().seconds)
    with project.lock:
        payload = build_tune_payload(
            metric_config=config,
            internal=internal,
            project_name=project.name,
            false_alert_budget=budget,
            **seeds,
        )
    if not payload.get("points"):
        raise NotReadyError(
            f"{config.name} has no datapoints yet: run the pipeline's load step first."
        )
    payload["save_url"] = save_url
    payload["labels_save_url"] = labels_save_url
    payload["autotune_url"] = autotune_url
    if save_url:
        # Apply writes in place and the page keeps tuning (no dtk tune shutdown).
        payload["apply_mode"] = "local"
    from detectkit.utils.json_utils import json_dumps_sorted  # noqa: PLC0415

    # JSON-safe (NaN → null), exactly as the dtk tune page inlines it
    return dict(json.loads(json_dumps_sorted(payload)))


def _json(body: bytes | dict[str, Any]) -> dict[str, Any]:
    if isinstance(body, dict):
        return body
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidRequestError(f"the body is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise InvalidRequestError("the body must be a JSON object")
    return data


def apply_tuned(
    project: ProjectHandle, actor: Actor, name: str, body: bytes | dict[str, Any]
) -> dict[str, Any]:
    """**Apply**: merge the cockpit's knobs into the metric's YAML (archived first)."""
    from detectkit.config.metric_config import MetricConfig  # noqa: PLC0415
    from detectkit.tuning.config_writer import apply_tuned_config  # noqa: PLC0415
    from detectkit.tuning.server import _parse_tuned_detectors  # noqa: PLC0415

    payload = _json(body)
    consecutive = payload.get("consecutive_anomalies")
    window_update: tuple[str | None, float | None] | None = None
    if "anomaly_window" in payload or "min_anomaly_share" in payload:
        raw_window = payload.get("anomaly_window")
        raw_share = payload.get("min_anomaly_share")
        window_update = (
            None if raw_window is None else str(raw_window),
            None if raw_share is None else float(raw_share),
        )
    with project.lock:
        entry = project.find_metric(name)
        if entry is None:
            raise InvalidRequestError(f"unknown metric: {name}")
        path = project.abs_path(entry[0])
        try:
            applied = apply_tuned_config(
                original_path=path,
                project_root=project.project_root,
                detectors=_parse_tuned_detectors(payload),
                consecutive_anomalies=None if consecutive is None else int(consecutive),
                anomaly_window_update=window_update,
            )
        except Exception as exc:  # noqa: BLE001 - the knobs are the user's to fix and retry
            raise InvalidRequestError(f"invalid config: {exc}") from exc
        fresh = MetricConfig.from_yaml_file(path)
        project.replace_metrics([(p, fresh if c.name == name else c) for p, c in project.metrics])
    project.emit(
        ActionEvent(
            "metric_tune_apply",
            project.name,
            actor,
            name,
            {"archived": str(applied.archived), "updated": list(applied.updated)},
        )
    )
    return {
        "saved": str(applied.saved),
        "archived": str(applied.archived),
        "updated": list(applied.updated),
        "preserved": list(applied.preserved),
    }


def save_labels(
    project: ProjectHandle, actor: Actor, name: str, body: bytes | dict[str, Any]
) -> dict[str, Any]:
    """**Save incidents**: validate, then write a new versioned labels file."""
    import yaml  # noqa: PLC0415

    from detectkit.autotune.labels import (  # noqa: PLC0415
        parse_incident_labels,
        versioned_labels_path,
    )

    payload = _json(body)
    _path, config = project.require_metric(name)
    text = str(payload.get("yaml", ""))
    try:
        parse_incident_labels(
            yaml.safe_load(text),
            interval_seconds=config.get_interval().seconds,
            metric_name=config.name,
        )
    except Exception as exc:  # noqa: BLE001 - the labels are the user's to fix and retry
        raise InvalidRequestError(f"invalid labels: {exc}") from exc
    folder = project.project_root / "incidents" / config.name
    with project.lock:
        folder.mkdir(parents=True, exist_ok=True)
        out = versioned_labels_path(folder, config.name, str(payload.get("name", "")))
        out.write_text(text, encoding="utf-8")
    project.emit(ActionEvent("labels_save", project.name, actor, name, {"file": str(out)}))
    return {"saved": str(out)}


def run_autotune(
    project: ProjectHandle, name: str, body: bytes | dict[str, Any], echo: Any = None
) -> dict[str, Any]:
    """**Run autotune**: the advisory search over the window shown; persists nothing."""
    from detectkit.tuning.server import _run_autotune  # noqa: PLC0415

    payload = _json(body)
    _path, config = project.require_metric(name)
    internal = project.require_internal()
    srv = SimpleNamespace(
        echo=echo or (lambda _line: None),
        metric_config=config,
        internal_manager=internal,
        metric=config.name,
        interval_seconds=config.get_interval().seconds,
    )
    with project.lock:
        try:
            return _run_autotune(srv, json.dumps(payload).encode("utf-8"))  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001 - surfaced to the page, which keeps tuning
            raise InvalidRequestError(f"autotune failed: {exc}") from exc

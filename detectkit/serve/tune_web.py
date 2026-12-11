"""``/tune/{project}/{metric}``: the ``dtk tune`` cockpit on the platform (RFC 0001 4d).

The same committed ``tune.js`` bundle and the same payload as ``dtk tune``
(:func:`~detectkit.tuning.build_tune_payload` over the served state database), built
in-process and lock-free: the cockpit recomputes in the browser and reads nothing
after the page loads. What changes is where its two buttons post:

- **Apply** posts to ``/api/v1/…/metrics/{m}/tune/apply``, which merges the knobs into
  the metric's YAML as a config change through the store (a pull request in ``pr``
  mode). Offered to editors when the server takes config changes.
- **Save incidents** posts to ``…/tune/labels``: a new labels file through the store.
  Offered to anyone identified when the server takes config changes.

Without a button's right the cockpit opens as a preview: every knob recomputes, nothing
is written. The server-side Autotune mode is not offered here: an agent or a script
runs ``run_autotune`` and proposes its result instead.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from detectkit.control.registry import ProjectRegistry
from detectkit.serve.api_v1 import PREFIX as API_PREFIX

PREFIX = "/tune"

_EDITORS = ("editor", "operator", "admin")


def _seeds(root: Any, metric: str, interval_seconds: int) -> dict[str, Any]:
    """The newest ``incidents/<metric>/`` labels, as ``dtk tune`` seeds them (best effort)."""
    from detectkit.autotune.labels import (  # noqa: PLC0415
        load_alert_reviews,
        load_capture_windows,
        load_incidents_for_display,
        newest_labels_file,
    )

    newest = newest_labels_file(root / "incidents" / metric)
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
    registry: ProjectRegistry,
    project: str,
    metric: str,
    *,
    writes: dict[str, Any] | None,
) -> dict[str, Any]:
    """The cockpit's payload for *metric*, with the buttons this viewer may use."""
    from detectkit.tuning import build_tune_payload  # noqa: PLC0415

    handle = registry.get(project)
    _path, config = handle.require_metric(metric)
    internal = handle.require_internal()
    budget = config.false_alert_budget
    if budget is None:
        budget = getattr(handle.project_config, "false_alert_budget", None)
    seeds = _seeds(handle.project_root, metric, config.get_interval().seconds)
    with handle.lock:
        payload = build_tune_payload(
            metric_config=config,
            internal=internal,
            project_name=handle.name,
            false_alert_budget=budget,
            **seeds,
        )

    role = (writes or {}).get("role")
    mode = (writes or {}).get("config_writes")
    base = f"{API_PREFIX}/projects/{quote(project, safe='')}/metrics/{quote(metric, safe='')}/tune"
    can_apply = mode is not None and role in _EDITORS
    payload["save_url"] = f"{base}/apply" if can_apply else None
    payload["labels_save_url"] = f"{base}/labels" if mode is not None and role else None
    payload["autotune_url"] = None
    payload["apply_mode"] = mode if can_apply else None
    if not can_apply:
        why = (
            "this server takes no config changes"
            if mode is None
            else "applying needs the editor role"
        )
        payload["preview_note"] = (
            f"Preview: the knobs recompute live, but {why}. Copy the effective config, "
            "or ask an editor to apply it."
        )
    payload["autotune_note"] = (
        "Autotune runs as a job on the platform: use run_autotune (MCP or "
        "POST …/jobs/autotune), then propose its result."
    )
    return payload

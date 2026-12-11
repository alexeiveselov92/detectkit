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
is written.

- **Run autotune** (editors) posts to ``…/tune/autotune``, which starts the advisory
  autotune as a job (``run_autotune``) over the window shown and answers with its id and
  a ``poll_url``; the cockpit polls ``GET …/tune/autotune/{job}`` until the job ends,
  then re-seeds every knob from the result, as ``dtk tune`` does. Nothing is persisted.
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
    can_autotune = writes is not None and role in _EDITORS
    payload["autotune_url"] = f"{base}/autotune" if can_autotune else None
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
    if not can_autotune:
        payload["autotune_note"] = (
            "Autotune needs the editor role on a server started with --enable-writes."
        )
    return payload


def start_autotune(
    platform: Any, actor: Any, project: str, metric: str, body: dict[str, Any]
) -> dict[str, Any]:
    """The cockpit's Run autotune: an advisory autotune job over the window shown."""
    from detectkit.serve import write_tools as w  # noqa: PLC0415
    from detectkit.tuning.server import _autotune_window  # noqa: PLC0415

    _path, config = platform.runtime(project).handle.require_metric(metric)
    from_dt, to_dt, _desc = _autotune_window(body.get("window"), config.get_interval().seconds)
    fmt = "%Y-%m-%d %H:%M:%S"
    text = body.get("yaml")
    out = w.run_autotune(
        platform,
        actor,
        project=project,
        metric=metric,
        from_ts=from_dt.strftime(fmt) if from_dt else None,
        to_ts=to_dt.strftime(fmt) if to_dt else None,
        labels_yaml=text if isinstance(text, str) and text.strip() else None,
        scoring=body.get("scoring") or None,
    )
    out["poll_url"] = (
        f"{API_PREFIX}/projects/{quote(project, safe='')}/metrics/"
        f"{quote(metric, safe='')}/tune/autotune/{quote(str(out['job_id']), safe='')}"
    )
    return out


def poll_autotune(platform: Any, project: str, metric: str, job_id: str) -> dict[str, Any]:
    """The job's state for the cockpit; once done, the result in ``dtk tune``'s shape."""
    from detectkit.control.errors import InvalidRequestError  # noqa: PLC0415
    from detectkit.serve import write_tools as w  # noqa: PLC0415
    from detectkit.tuning.payload import reseed_from_advisory  # noqa: PLC0415

    rt = platform.runtime(project)
    _path, config = rt.handle.require_metric(metric)
    view = platform.job_view(rt, job_id, 8)
    if view is None or view.get("kind") != w.ADVISORY_KIND:
        raise InvalidRequestError(f"{job_id} is not an advisory autotune job")
    out: dict[str, Any] = {
        "job_id": job_id,
        "status": view.get("status"),
        "log_tail": view.get("log_tail") or [],
    }
    result = view.get("result")
    if view.get("status") == "done" and isinstance(result, dict):
        if result.get("metric") != metric:
            raise InvalidRequestError(
                f"job {job_id} tuned {result.get('metric')!r}, not {metric!r}"
            )
        out["result"] = reseed_from_advisory(result, config.get_interval().seconds)
    return out

"""The phase-3a write tools, as plain functions over a :class:`Platform`.

Each function is one MCP tool's body: it resolves the project, checks the
actor's role, runs the control-layer action, writes the audit row (allowed,
denied or failed) and returns a JSON-serializable result.
:mod:`detectkit.serve.mcp_app` registers them only when ``dtk serve`` runs with
``--enable-writes``.

Roles (:mod:`detectkit.control.roles`): ``run_pipeline`` needs ``editor`` for
``load``/``detect`` and ``operator`` once ``alert`` is among the steps (a run
that alerts pages people); ``unlock`` needs ``operator``; ``clean`` needs
``admin``. ``get_job`` / ``list_jobs`` are reads. ``unlock`` and ``clean`` take
two steps: the ``preview_*`` tool changes nothing, shows what would change and
returns a confirmation token the action requires.

No tool here sends an alert itself — only a spawned ``dtk run`` with the
``alert`` step ever does, exactly as when the scheduler runs it.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from detectkit.cli.commands.run import select_metrics
from detectkit.control import actions, proposals, queries
from detectkit.control.actor import Actor
from detectkit.control.errors import (
    ConflictError,
    ControlError,
    InvalidRequestError,
    NotFoundError,
)
from detectkit.control.overview import _LOCK_DETECTOR_ID, _LOCK_PROCESS_TYPE
from detectkit.control.roles import Role
from detectkit.serve.platform import Platform, ProjectRuntime, _iso

DEFAULT_STEPS = ["load", "detect"]
_JOB_TAIL_DEFAULT = 50
_JOB_TAIL_CAP = 200
_LIST_JOBS_DEFAULT = 20
_LIST_JOBS_CAP = 100


def _perform(
    platform: Platform,
    rt: ProjectRuntime,
    actor: Actor,
    action: str,
    needed: Role,
    *,
    target: str | None,
    params: dict[str, Any],
    run: Callable[[], dict[str, Any]],
    detail_key: str | None = None,
) -> dict[str, Any]:
    """Authorize → run → audit, with refusals and failures audited too."""
    try:
        platform.roles.require(actor, needed, action)
    except ControlError as exc:
        platform.audit(
            rt, actor, action, target=target, params=params, result="denied", detail=str(exc)
        )
        raise
    try:
        result = run()
    except Exception as exc:
        platform.audit(
            rt, actor, action, target=target, params=params, result="error", detail=str(exc)
        )
        raise
    platform.audit(
        rt,
        actor,
        action,
        target=target,
        params=params,
        result="ok",
        detail=(
            str(result.get(detail_key) or result.get("file") or "") or None if detail_key else None
        ),
        job_id=result.get("job_id"),
    )
    return result


def _start_job(
    platform: Platform, rt: ProjectRuntime, actor: Actor, result: dict[str, Any]
) -> dict[str, Any]:
    job = rt.jobs.get(result["job_id"])
    if job is not None:
        platform.track(rt, job, actor)
    return {
        **result,
        "project": rt.handle.name,
        "status": "running",
        "next": "poll get_job with this job_id until status is no longer 'running'",
    }


# ── run_pipeline ────────────────────────────────────────────────────────────


def run_pipeline(
    platform: Platform,
    actor: Actor,
    *,
    project: str | None,
    select: str,
    steps: list[str] | None,
    from_ts: str | None,
    to_ts: str | None,
) -> dict[str, Any]:
    rt = platform.runtime(project)
    chosen = list(steps) if steps else list(DEFAULT_STEPS)
    needed = Role.operator if "alert" in chosen else Role.editor
    params = {"select": select, "steps": chosen, "from": from_ts, "to": to_ts}

    def run() -> dict[str, Any]:
        _require_in_scope(rt, select)
        result = actions.start_run(
            rt.handle,
            rt.jobs,
            actor,
            select=select,
            steps=chosen,
            from_date=from_ts,
            to_date=to_ts,
        )
        return _start_job(platform, rt, actor, result)

    return _perform(
        platform, rt, actor, "run_pipeline", needed, target=select, params=params, run=run
    )


def _require_in_scope(rt: ProjectRuntime, select: str) -> list[str]:
    """The in-scope metric names *select* matches; refuse a selector outside the scope."""
    try:
        matched = [c.name for _p, c in select_metrics(select, rt.handle.project_root)]
    except ValueError as exc:
        raise InvalidRequestError(f"Error in selector {select!r}: {exc}") from exc
    outside = sorted(set(matched) - rt.handle.metric_names)
    if outside:
        raise InvalidRequestError(
            f"selector {select!r} reaches metrics outside this server's scope "
            f"({rt.handle.selector!r}): {', '.join(outside[:10])}"
        )
    if not matched:
        raise InvalidRequestError(f"selector {select!r} matches no metric")
    return matched


# ── jobs (reads) ────────────────────────────────────────────────────────────


def get_job(platform: Platform, *, project: str | None, job_id: str, tail: int) -> dict[str, Any]:
    rt = platform.runtime(project)
    lines = max(0, min(int(tail), _JOB_TAIL_CAP))
    view = platform.job_view(rt, job_id, lines)
    if view is None:
        raise NotFoundError(f"unknown job: {job_id}")
    if view.get("kind") == ADVISORY_KIND and view.get("status") == "done":
        view["proposal"] = _autotune_proposal_preview(platform, rt, view.get("result"))
    return view


def stop_job(
    platform: Platform, actor: Actor, *, project: str | None, job_id: str
) -> dict[str, Any]:
    """Stop a running job. Its starter may stop it as an editor; anyone else needs operator.

    A job runs on the replica that spawned it. Another replica sees its persisted state
    but holds no process to stop, so it refuses instead of pretending.
    """
    rt = platform.runtime(project)
    view = platform.job_view(rt, job_id, 0)
    if view is None:
        raise NotFoundError(f"unknown job: {job_id}")
    starter = view.get("actor")
    needed = Role.editor if starter and starter == actor.identity else Role.operator

    def run() -> dict[str, Any]:
        if view.get("status") != "running":
            raise InvalidRequestError(f"job {job_id} is not running ({view.get('status')})")
        if rt.jobs.get(job_id) is None:
            raise ConflictError(
                f"job {job_id} runs on another replica of this server; it can only be "
                "stopped there"
            )
        actions.stop_job(rt.handle, rt.jobs, actor, job_id)
        return {"project": rt.handle.name, "job_id": job_id, "status": "stopping"}

    return _perform(
        platform, rt, actor, "stop_job", needed, target=job_id, params={"job_id": job_id}, run=run
    )


def draft(
    platform: Platform, actor: Actor, *, project: str | None, run: Callable[[], dict[str, Any]]
) -> dict[str, Any]:
    """An editor helper that changes nothing: validate a draft, read an OSI model.

    Editor role, no audit row (nothing happens). Any failure is the draft's fault, so
    it answers 400 with the message, as ``dtk ui`` does.
    """
    platform.runtime(project)
    platform.roles.require(actor, Role.editor, "editing metric drafts")
    try:
        return run()
    except ControlError:
        raise
    except Exception as exc:  # noqa: BLE001 - a bad draft is the caller's error
        raise InvalidRequestError(str(exc)) from exc


def list_jobs(platform: Platform, *, project: str | None, limit: int) -> dict[str, Any]:
    rt = platform.runtime(project)
    n = max(1, min(int(limit), _LIST_JOBS_CAP))
    jobs = platform.list_jobs(rt, n)
    return {"project": rt.handle.name, "count": len(jobs), "jobs": jobs}


# ── advisory autotune (phase 3d) ────────────────────────────────────────────

ADVISORY_KIND = "autotune_advisory"


def run_autotune(
    platform: Platform,
    actor: Actor,
    *,
    project: str | None,
    metric: str,
    from_ts: str | None,
    to_ts: str | None,
    labels_yaml: str | None,
    scoring: str | None,
) -> dict[str, Any]:
    rt = platform.runtime(project)
    params = {
        "metric": metric,
        "from": from_ts,
        "to": to_ts,
        "scoring": scoring,
        "labels_bytes": len(labels_yaml or ""),
    }

    def run() -> dict[str, Any]:
        _path, config = rt.handle.require_metric(metric)
        labels_path = _labels_tempfile(metric, config, labels_yaml) if labels_yaml else None
        try:
            result = actions.start_advisory_autotune(
                rt.handle,
                rt.jobs,
                actor,
                metric,
                from_date=from_ts,
                to_date=to_ts,
                scoring=scoring,
                labels_path=labels_path,
            )
        except Exception:
            if labels_path:
                Path(labels_path).unlink(missing_ok=True)
            raise
        out = _start_job(platform, rt, actor, result)
        out["note"] = (
            "advisory: nothing is persisted. When done, get_job shows the winner and the "
            "proposed YAML"
            + (
                "; propose_autotune_result turns it into a config change"
                if platform.config_store is not None
                else " (config writes are off, so it can't become a proposal here)"
            )
        )
        return out

    return _perform(
        platform, rt, actor, "run_autotune", Role.editor, target=metric, params=params, run=run
    )


def _labels_tempfile(metric: str, config: Any, text: Any) -> str:
    """Validate request labels, then hand them to the job as a private temp file."""
    import yaml as _yaml  # noqa: PLC0415

    from detectkit.autotune.labels import parse_incident_labels  # noqa: PLC0415

    if not isinstance(text, str):
        raise InvalidRequestError("'labels_yaml' must be a string")
    try:
        parse_incident_labels(
            _yaml.safe_load(text),
            interval_seconds=config.get_interval().seconds,
            metric_name=metric,
        )
    except Exception as exc:  # noqa: BLE001 - every schema failure is the caller's input
        raise InvalidRequestError(f"invalid incident labels: {exc}") from exc
    fd, path = tempfile.mkstemp(prefix="dtk-labels-", suffix=".yml")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def _autotune_proposal_preview(
    platform: Platform, rt: ProjectRuntime, result: Any
) -> dict[str, Any]:
    if platform.config_store is None:
        return {"available": False, "reason": "config writes are off on this server"}
    if not isinstance(result, dict):
        return {"available": False, "reason": "the job reported no result"}
    try:
        change = proposals.plan_autotune(
            rt.handle, platform.config_store, str(result.get("metric")), result
        )
    except ControlError as exc:
        return {"available": False, "reason": str(exc)}
    return {
        "available": True,
        "summary": change.summary,
        "path": change.path,
        "proposed_yaml": change.text,
        "base_digest": change.base_digest,
        "next": "propose_autotune_result with this job_id opens the change",
    }


def propose_autotune_result(
    platform: Platform, actor: Actor, *, project: str | None, job_id: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"job_id": job_id}

    def run() -> dict[str, Any]:
        view = platform.job_view(rt, job_id, 0)
        if view is None:
            raise NotFoundError(f"unknown job: {job_id}")
        if view.get("kind") != ADVISORY_KIND:
            raise InvalidRequestError(f"job {job_id} is not an advisory autotune (run_autotune)")
        if view.get("status") != "done" or not isinstance(view.get("result"), dict):
            raise InvalidRequestError(
                f"job {job_id} has no result to propose (status: {view.get('status')})"
            )
        result = view["result"]
        change = proposals.plan_autotune(rt.handle, store, str(result.get("metric")), result)
        return {
            "project": rt.handle.name,
            "job_id": job_id,
            "score": result.get("score"),
            "scoring_metric": result.get("scoring_metric"),
            "mode": result.get("mode"),
            **store.submit(rt.handle, change, actor),
        }

    return _perform(
        platform,
        rt,
        actor,
        "propose_autotune_result",
        Role.editor,
        target=job_id,
        params=params,
        run=run,
        detail_key="pull_request",
    )


# ── unlock (two steps) ──────────────────────────────────────────────────────


def preview_unlock(
    platform: Platform, actor: Actor, *, project: str | None, select: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    params = {"select": select}

    def run() -> dict[str, Any]:
        names = _require_in_scope(rt, select)
        internal = rt.handle.require_internal()
        locked = []
        with rt.handle.lock:
            for name in names:
                row = internal.check_lock(name, _LOCK_DETECTOR_ID, _LOCK_PROCESS_TYPE)
                if row is not None:
                    locked.append(
                        {
                            "metric": name,
                            "status": row.get("status"),
                            "started_at": _iso(row.get("started_at")),
                            "updated_at": _iso(row.get("updated_at")),
                        }
                    )
        token, expires = platform.confirmer.issue(
            action="unlock", project=rt.handle.name, target=select, actor=actor.identity
        )
        return {
            "project": rt.handle.name,
            "select": select,
            "matched_metrics": len(names),
            "locked": locked,
            "warning": (
                "clearing a lock held by a run that is still alive lets a second run start "
                "on the same metric; unlock only stuck locks"
            ),
            "confirmation": token,
            "confirmation_expires_at": expires,
        }

    return _perform(
        platform, rt, actor, "preview_unlock", Role.operator, target=select, params=params, run=run
    )


def unlock(
    platform: Platform, actor: Actor, *, project: str | None, select: str, confirmation: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    params = {"select": select}

    def run() -> dict[str, Any]:
        platform.confirmer.check(
            confirmation,
            action="unlock",
            project=rt.handle.name,
            target=select,
            actor=actor.identity,
        )
        _require_in_scope(rt, select)
        result = actions.start_unlock(rt.handle, rt.jobs, actor, select=select)
        return _start_job(platform, rt, actor, result)

    return _perform(
        platform, rt, actor, "unlock", Role.operator, target=select, params=params, run=run
    )


# ── clean (two steps) ───────────────────────────────────────────────────────


def preview_clean(
    platform: Platform, actor: Actor, *, project: str | None, metric: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    params = {"metric": metric}

    def run() -> dict[str, Any]:
        rt.handle.require_metric(metric)
        preview = queries.clean_preview(rt.handle, rt.jobs, metric)
        token, expires = platform.confirmer.issue(
            action="clean", project=rt.handle.name, target=metric, actor=actor.identity
        )
        return {
            "project": rt.handle.name,
            **preview,
            "confirmation": token,
            "confirmation_expires_at": expires,
        }

    return _perform(
        platform, rt, actor, "preview_clean", Role.admin, target=metric, params=params, run=run
    )


def clean(
    platform: Platform, actor: Actor, *, project: str | None, metric: str, confirmation: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    params = {"metric": metric}

    def run() -> dict[str, Any]:
        platform.confirmer.check(
            confirmation,
            action="clean",
            project=rt.handle.name,
            target=metric,
            actor=actor.identity,
        )
        rt.handle.require_metric(metric)
        result = actions.start_clean(rt.handle, rt.jobs, actor, metric=metric)
        return _start_job(platform, rt, actor, result)

    return _perform(platform, rt, actor, "clean", Role.admin, target=metric, params=params, run=run)


# ── config proposals (phase 3b) ─────────────────────────────────────────────


def _store(platform: Platform) -> Any:
    if platform.config_store is None:
        raise InvalidRequestError("config writes are off on this server (--config-writes)")
    return platform.config_store


def get_metric_source(platform: Platform, *, project: str | None, metric: str) -> dict[str, Any]:
    rt = platform.runtime(project)
    return {
        "project": rt.handle.name,
        **proposals.get_metric_source(rt.handle, _store(platform), metric),
    }


def list_proposals(
    platform: Platform, *, project: str | None, metric: str | None
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    if store.mode != "pr":
        return {
            "project": rt.handle.name,
            "mode": store.mode,
            "count": 0,
            "proposals": [],
            "note": "local mode writes changes in place; there are no open proposals",
        }
    found = store.list_proposals(rt.handle, metric)
    return {"project": rt.handle.name, "mode": "pr", "count": len(found), "proposals": found}


def propose_metric_change(
    platform: Platform,
    actor: Actor,
    *,
    project: str | None,
    metric: str,
    yaml: str,
    base_digest: str,
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"metric": metric, "base_digest": base_digest, "bytes": len(yaml or "")}

    def run() -> dict[str, Any]:
        change = proposals.plan_update(rt.handle, store, metric, yaml, base_digest)
        return {"project": rt.handle.name, **store.submit(rt.handle, change, actor)}

    return _perform(
        platform,
        rt,
        actor,
        "propose_metric_change",
        Role.editor,
        target=metric,
        params=params,
        run=run,
        detail_key="pull_request",
    )


def propose_tuned_config(
    platform: Platform,
    actor: Actor,
    *,
    project: str | None,
    metric: str,
    apply: dict[str, Any],
) -> dict[str, Any]:
    """The tune cockpit's Apply (RFC 0001 4d): its knobs, merged into a config change.

    *apply* is the body the cockpit posts to its Apply URL (``detectors`` and the
    alert rule), read exactly as ``dtk tune``'s localhost server reads it. Merged
    against the store's current text like an autotune result; editor role.
    """
    from detectkit.tuning.server import _parse_tuned_detectors  # noqa: PLC0415

    rt = platform.runtime(project)
    store = _store(platform)
    params = {"metric": metric}

    def run() -> dict[str, Any]:
        try:
            detectors = _parse_tuned_detectors(apply)
            consecutive = apply.get("consecutive_anomalies")
            consecutive = None if consecutive is None else int(consecutive)
            window_update: tuple[str | None, float | None] | None = None
            if "anomaly_window" in apply or "min_anomaly_share" in apply:
                raw_window, raw_share = apply.get("anomaly_window"), apply.get("min_anomaly_share")
                window_update = (
                    None if raw_window is None else str(raw_window),
                    None if raw_share is None else float(raw_share),
                )
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise InvalidRequestError(f"not a tune Apply body: {exc}") from exc
        types = ", ".join(sorted({d.type for d in detectors}))
        change = proposals.plan_tuned(
            rt.handle,
            store,
            metric,
            detectors,
            consecutive_anomalies=consecutive,
            anomaly_window_update=window_update,
            summary=f"apply dtk tune to {metric}: {types}",
        )
        return {"project": rt.handle.name, **store.submit(rt.handle, change, actor)}

    return _perform(
        platform,
        rt,
        actor,
        "propose_tuned_config",
        Role.editor,
        target=metric,
        params=params,
        run=run,
        detail_key="pull_request",
    )


def propose_metric_create(
    platform: Platform, actor: Actor, *, project: str | None, yaml: str, folder: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"folder": folder, "bytes": len(yaml or "")}

    def run() -> dict[str, Any]:
        change = proposals.plan_create(rt.handle, store, yaml, folder)
        return {"project": rt.handle.name, **store.submit(rt.handle, change, actor)}

    return _perform(
        platform,
        rt,
        actor,
        "propose_metric_create",
        Role.editor,
        target=None,
        params=params,
        run=run,
        detail_key="pull_request",
    )


def preview_delete_metric(
    platform: Platform, actor: Actor, *, project: str | None, metric: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"metric": metric}

    def run() -> dict[str, Any]:
        change = proposals.plan_delete(rt.handle, store, metric)
        token, expires = platform.confirmer.issue(
            action="delete_metric", project=rt.handle.name, target=metric, actor=actor.identity
        )
        return {
            "project": rt.handle.name,
            "metric": metric,
            "path": change.path,
            "mode": store.mode,
            "effect": (
                "opens a pull request removing the file"
                if store.mode == "pr"
                else "archives the file to metrics/.history/ and removes it"
            ),
            "note": "the metric's rows in the _dtk_* tables stay until `dtk clean` prunes them",
            "confirmation": token,
            "confirmation_expires_at": expires,
        }

    return _perform(
        platform,
        rt,
        actor,
        "preview_delete_metric",
        Role.admin,
        target=metric,
        params=params,
        run=run,
    )


def propose_metric_delete(
    platform: Platform, actor: Actor, *, project: str | None, metric: str, confirmation: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"metric": metric}

    def run() -> dict[str, Any]:
        platform.confirmer.check(
            confirmation,
            action="delete_metric",
            project=rt.handle.name,
            target=metric,
            actor=actor.identity,
        )
        change = proposals.plan_delete(rt.handle, store, metric)
        return {"project": rt.handle.name, **store.submit(rt.handle, change, actor)}

    return _perform(
        platform,
        rt,
        actor,
        "propose_metric_delete",
        Role.admin,
        target=metric,
        params=params,
        run=run,
        detail_key="pull_request",
    )


# ── alert suppression + incident labels (phase 3c) ──────────────────────────


def preview_suppress_alerts(
    platform: Platform, actor: Actor, *, project: str | None, metric: str, until: str
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"metric": metric, "until": until}

    def run() -> dict[str, Any]:
        change, kept = proposals.plan_suppress(rt.handle, store, metric, until)
        target = f"{metric}@{until.strip()}"
        token, expires = platform.confirmer.issue(
            action="suppress_alerts", project=rt.handle.name, target=target, actor=actor.identity
        )
        _path, config = rt.handle.require_metric(metric)
        return {
            "project": rt.handle.name,
            "metric": metric,
            "until": until.strip(),
            "alerting_blocks": len(config.alerting or []),
            "mode": store.mode,
            "effect": (
                "opens a pull request; suppression starts once it is merged and deployed"
                if store.mode == "pr"
                else "writes the file; the next run's alert step honors it"
            ),
            "layout_kept": kept,
            "proposed_yaml": change.text,
            "base_digest": change.base_digest,
            "confirmation": token,
            "confirmation_expires_at": expires,
        }

    return _perform(
        platform,
        rt,
        actor,
        "preview_suppress_alerts",
        Role.operator,
        target=metric,
        params=params,
        run=run,
    )


def suppress_alerts(
    platform: Platform,
    actor: Actor,
    *,
    project: str | None,
    metric: str,
    until: str,
    confirmation: str,
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"metric": metric, "until": until}

    def run() -> dict[str, Any]:
        platform.confirmer.check(
            confirmation,
            action="suppress_alerts",
            project=rt.handle.name,
            target=f"{metric}@{(until or '').strip()}",
            actor=actor.identity,
        )
        change, _kept = proposals.plan_suppress(rt.handle, store, metric, until)
        return {"project": rt.handle.name, **store.submit(rt.handle, change, actor)}

    return _perform(
        platform,
        rt,
        actor,
        "suppress_alerts",
        Role.operator,
        target=metric,
        params=params,
        run=run,
        detail_key="pull_request",
    )


def save_incident_labels(
    platform: Platform,
    actor: Actor,
    *,
    project: str | None,
    metric: str,
    labels_yaml: str,
    name: str,
) -> dict[str, Any]:
    rt = platform.runtime(project)
    store = _store(platform)
    params = {"metric": metric, "name": name, "bytes": len(labels_yaml or "")}

    def run() -> dict[str, Any]:
        change = proposals.plan_labels(rt.handle, store, metric, labels_yaml, name)
        return {"project": rt.handle.name, **store.submit(rt.handle, change, actor)}

    return _perform(
        platform,
        rt,
        actor,
        "save_incident_labels",
        Role.reader,
        target=metric,
        params=params,
        run=run,
        detail_key="pull_request",
    )

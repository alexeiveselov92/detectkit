"""Every mutation, behind one seam: pipeline jobs and metric-file changes.

Each action takes the :class:`~detectkit.control.project.ProjectHandle` it acts
on, the :class:`~detectkit.control.actor.Actor` performing it, and its own
arguments (validated here, so every door gets the same refusals). On success it
hands an :class:`ActionEvent` to ``ProjectHandle.on_action`` — the seam the
hosted platform's audit log attaches to — and returns a JSON-serializable result.

Two families:

- **Jobs** (``start_run`` … ``stop_job``) spawn the real ``dtk`` CLI as a
  subprocess (see :mod:`detectkit.control.commands`); the spawned command takes
  its own pipeline lock. Only one ``run``/``autotune``/``unlock``/``clean`` job
  runs at a time; ``tune`` jobs are the exception (one per metric).
- **Metric files** (``create_metric`` / ``update_metric`` / ``delete_metric``)
  go through :mod:`detectkit.control.metric_files` — validate before write,
  archive the previous file to ``metrics/.history/<metric>/`` — and never touch
  the database. They replace the handle's in-memory metric list, so they run
  under the handle's lock, which also serializes two concurrent saves.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from detectkit.control import commands
from detectkit.control.actor import Actor
from detectkit.control.errors import ConflictError, InvalidRequestError, NotFoundError
from detectkit.control.jobs import Job, JobManager
from detectkit.control.metric_files import (
    create_metric_file,
    delete_metric_file,
    update_metric_file,
)
from detectkit.control.project import ProjectHandle

_VALID_STEPS = {"load", "detect", "alert"}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}:\d{2})?$")
_TUNER_URL_RE = re.compile(r"Tuner:\s*(\S+)")
DEFAULT_TUNE_URL_TIMEOUT = 90.0
_BUSY = "a pipeline job is already running"


@dataclass(frozen=True)
class ActionEvent:
    """One completed action, as the audit seam receives it."""

    action: str
    project: str
    actor: Actor
    target: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


# ── argument validation ─────────────────────────────────────────────────────


def _select(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise InvalidRequestError("'select' must be a non-empty string (max 200 chars)")
    return value


def _date(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _DATE_RE.match(value):
        raise InvalidRequestError(f"'{field_name}' must match YYYY-MM-DD or YYYY-MM-DD HH:MM:SS")
    return value


def _steps(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise InvalidRequestError("'steps' must be a non-empty list")
    steps = [str(s) for s in value]
    bad = [s for s in steps if s not in _VALID_STEPS]
    if bad:
        raise InvalidRequestError(f"invalid steps: {bad}; choose from {sorted(_VALID_STEPS)}")
    return steps


def _metric_name(project: ProjectHandle, value: Any) -> str:
    """A metric argument naming an in-scope metric (unknown → 400, like a bad field)."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequestError("'metric' must be a non-empty string")
    if project.find_metric(value) is None:
        raise InvalidRequestError(f"unknown metric: {value}")
    return value


# ── jobs ────────────────────────────────────────────────────────────────────


def _spawn_pipeline(
    project: ProjectHandle, jobs: JobManager, actor: Actor, kind: str, select: str, argv: list[str]
) -> dict[str, Any]:
    job = jobs.spawn_pipeline(
        kind,
        f"{kind} --select {select}",
        argv,
        cwd=project.project_root,
        env=commands.subprocess_env(),
    )
    if job is None:
        raise ConflictError(_BUSY)
    project.emit(ActionEvent(kind, project.name, actor, select, {"job_id": job.id}))
    return {"job_id": job.id}


def start_run(
    project: ProjectHandle,
    jobs: JobManager,
    actor: Actor,
    *,
    select: Any,
    steps: Any = None,
    from_date: Any = None,
    to_date: Any = None,
    full_refresh: Any = False,
    force: Any = False,
) -> dict[str, Any]:
    """Start ``dtk run`` as a pipeline job; returns ``{"job_id": …}``."""
    sel = _select(select)
    argv = commands.pipeline_argv(
        select=sel,
        steps=_steps(steps or ["load", "detect", "alert"]),
        from_date=_date(from_date, "from"),
        to_date=_date(to_date, "to"),
        full_refresh=bool(full_refresh),
        force=bool(force),
        profile=project.profile_name,
    )
    return _spawn_pipeline(project, jobs, actor, "run", sel, argv)


def start_advisory_autotune(
    project: ProjectHandle,
    jobs: JobManager,
    actor: Actor,
    metric: str,
    *,
    from_date: Any = None,
    to_date: Any = None,
    scoring: Any = None,
    labels_path: str | None = None,
) -> dict[str, Any]:
    """Start an advisory autotune job for one metric (no lock, persists nothing).

    One per project at a time (the search is CPU-bound); it never blocks, and is
    never blocked by, a pipeline job — it only reads ``_dtk_datapoints``.
    """
    _path, config = project.require_metric(metric)
    if config.autotune is not None and not config.autotune.enabled:
        raise InvalidRequestError(
            f"autotune is disabled in {metric}'s config (autotune.enabled: false)"
        )
    if scoring is not None and not isinstance(scoring, str):
        raise InvalidRequestError("'scoring' must be a string")
    if scoring:
        from detectkit.autotune.runner import resolve_scoring  # noqa: PLC0415
        from detectkit.config.metric_config import AutoTuneConfig  # noqa: PLC0415

        try:
            resolve_scoring(scoring, AutoTuneConfig())
        except ValueError as exc:
            raise InvalidRequestError(str(exc)) from exc
    argv = commands.advise_argv(
        metric=metric,
        from_date=_date(from_date, "from"),
        to_date=_date(to_date, "to"),
        scoring=scoring or None,
        labels_path=labels_path,
        profile=project.profile_name,
    )
    job = jobs.spawn_single(
        "autotune_advisory",
        f"autotune (advisory) {metric}",
        argv,
        cwd=project.project_root,
        env=commands.subprocess_env(),
        metric=metric,
    )
    if job is None:
        raise ConflictError(
            "an advisory autotune is already running for this project; wait for it "
            "(get_job) or stop it first"
        )
    project.emit(ActionEvent("autotune_advisory", project.name, actor, metric, {"job_id": job.id}))
    return {"job_id": job.id}


def start_autotune(
    project: ProjectHandle,
    jobs: JobManager,
    actor: Actor,
    *,
    select: Any,
    from_date: Any = None,
    to_date: Any = None,
) -> dict[str, Any]:
    """Start ``dtk autotune`` as a pipeline job."""
    sel = _select(select)
    argv = commands.autotune_argv(
        select=sel,
        from_date=_date(from_date, "from"),
        to_date=_date(to_date, "to"),
        profile=project.profile_name,
    )
    return _spawn_pipeline(project, jobs, actor, "autotune", sel, argv)


def start_unlock(
    project: ProjectHandle, jobs: JobManager, actor: Actor, *, select: Any
) -> dict[str, Any]:
    """Start ``dtk unlock`` as a pipeline job."""
    sel = _select(select)
    argv = commands.unlock_argv(select=sel, profile=project.profile_name)
    return _spawn_pipeline(project, jobs, actor, "unlock", sel, argv)


def start_clean(
    project: ProjectHandle, jobs: JobManager, actor: Actor, *, metric: Any
) -> dict[str, Any]:
    """Start ``dtk clean --select <metric> --execute`` as a pipeline job.

    Per-metric by design, so the name is validated against the handle up front.
    It shares run/autotune/unlock's one-at-a-time gate (it deletes from the same
    ``_dtk_*`` tables), and it is refused while a tuner for the metric is open:
    the tuner's Apply rewrites the YAML the spawned clean re-reads, so a clean
    racing an Apply could delete a generation the preview never showed.
    """
    name = _metric_name(project, metric)
    if jobs.running_tune_for(name) is not None:
        raise ConflictError(f"a tuner for {name} is running — close it before cleaning")
    argv = commands.clean_argv(select=name, profile=project.profile_name)
    return _spawn_pipeline(project, jobs, actor, "clean", name, argv)


def start_tune(
    project: ProjectHandle,
    jobs: JobManager,
    actor: Actor,
    *,
    metric: Any,
    url_timeout: float = DEFAULT_TUNE_URL_TIMEOUT,
) -> dict[str, Any]:
    """Start ``dtk tune`` for one metric and wait for its cockpit URL.

    Tuners for different metrics run concurrently (each takes no pipeline
    lock), but a second tuner for the SAME metric would race the first on Apply
    (each writes the whole YAML from its own startup snapshot) — so a live
    session is reused: its URL comes back instead. A tuner that exits or times
    out before printing ``Tuner: <url>`` is killed, and the error carries its
    output tail.
    """
    name = _metric_name(project, metric)
    existing = jobs.running_tune_for(name)
    if existing is not None:
        with existing.lock:
            existing_url = existing.url
        if existing_url:
            return {"job_id": existing.id, "url": existing_url}
        raise ConflictError(f"a tuner for {name} is already starting")
    argv = commands.tune_argv(metric=name, profile=project.profile_name)
    job = jobs.spawn(
        "tune",
        f"tune --select {name}",
        argv,
        cwd=project.project_root,
        env=commands.subprocess_env(),
        metric=name,
    )
    line = jobs.wait_for_line(job, lambda ln: "Tuner:" in ln, url_timeout)
    if line is None:
        jobs.stop(job.id)
        tail = "\n".join(jobs.snapshot(job, 0)["lines"][-20:])
        raise ConflictError(f"tuner did not start in time — output:\n{tail}")
    match = _TUNER_URL_RE.search(line)
    url = match.group(1) if match else line.strip()
    jobs.set_url(job, url)
    project.emit(ActionEvent("tune", project.name, actor, name, {"job_id": job.id}))
    return {"job_id": job.id, "url": url}


def stop_job(project: ProjectHandle, jobs: JobManager, actor: Actor, job_id: str) -> dict[str, Any]:
    """Stop a running job."""
    if not jobs.stop(job_id):
        raise InvalidRequestError(f"no running job: {job_id}")
    project.emit(ActionEvent("stop", project.name, actor, job_id))
    return {"ok": True}


def job_status(jobs: JobManager, job_id: str, offset: int) -> dict[str, Any]:
    """One job's snapshot with log lines from the absolute *offset* (a read)."""
    job: Job | None = jobs.get(job_id)
    if job is None:
        raise NotFoundError(f"unknown job: {job_id}")
    return jobs.snapshot(job, offset)


# ── metric files ────────────────────────────────────────────────────────────


def _refuse_while_tuning(jobs: JobManager, name: str, why: Callable[[str], str]) -> None:
    if jobs.running_tune_for(name) is not None:
        raise ConflictError(why(name))


def create_metric(
    project: ProjectHandle, actor: Actor, *, text: Any, folder: Any = None
) -> dict[str, Any]:
    """Create ``metrics/[<folder>/]<name>.yml`` from raw YAML text.

    The new metric joins the handle's list even when it wouldn't match the
    handle's selector — whoever created it here expects to see it.
    """
    from detectkit.control.drafts import require_text

    body = require_text(text)
    if folder is None:
        folder = ""
    elif not isinstance(folder, str):
        raise InvalidRequestError("'folder' must be a string")
    with project.lock:
        written = create_metric_file(project_root=project.project_root, text=body, folder=folder)
        project.replace_metrics(
            sorted(
                [*project.metrics, (written.path, written.config)], key=lambda item: str(item[0])
            )
        )
    name = written.config.name
    project.emit(
        ActionEvent("metric_create", project.name, actor, name, {"file": str(written.path)})
    )
    return {"name": name, "file": str(written.path)}


def update_metric(
    project: ProjectHandle,
    jobs: JobManager,
    actor: Actor,
    name: str,
    *,
    text: Any,
    digest: Any = None,
) -> dict[str, Any]:
    """Overwrite one metric's YAML, archiving the previous version first.

    The lookup and the tuner guard run inside the lock, atomically with the
    write. The optional ``digest`` (from :func:`~detectkit.control.queries.metric_source`)
    makes a stale editor — one opened before a ``dtk tune`` Apply or another
    save — fail loudly instead of silently clobbering the newer config.
    """
    from detectkit.control.drafts import require_text

    body = require_text(text)
    if digest is not None and not isinstance(digest, str):
        raise InvalidRequestError("'digest' must be a string")
    with project.lock:
        entry = project.find_metric(name)
        if entry is None:
            raise NotFoundError(f"unknown metric: {name}")
        _refuse_while_tuning(
            jobs,
            name,
            lambda n: f"a tuner for {n} is running — Apply or close it first "
            "(its Apply would overwrite this edit)",
        )
        written = update_metric_file(
            project_root=project.project_root,
            path=project.abs_path(entry[0]),
            text=body,
            expected_digest=digest,
        )
        project.replace_metrics(
            [(p, written.config if c.name == name else c) for p, c in project.metrics]
        )
    renamed = written.config.name != name
    note = (
        f"renamed '{name}' → '{written.config.name}': rows under the old name stay "
        "in the _dtk_* tables until `dtk clean`"
        if renamed
        else None
    )
    archived = str(written.archived) if written.archived else None
    project.emit(
        ActionEvent(
            "metric_update",
            project.name,
            actor,
            name,
            {"renamed_to": written.config.name if renamed else None, "archived": archived},
        )
    )
    return {
        "name": written.config.name,
        "renamed_from": name if renamed else None,
        "archived": archived,
        "note": note,
        "file": str(written.path),
    }


def delete_metric(
    project: ProjectHandle, jobs: JobManager, actor: Actor, name: str, *, confirm: Any
) -> dict[str, Any]:
    """Delete one metric's YAML (archived first). *confirm* must echo the name.

    The echo is the server-side half of a confirmation dialog: a request that
    doesn't carry the exact metric name is refused, so nothing deletes a metric
    by accident. Rows in the ``_dtk_*`` tables stay until ``dtk clean``.
    """
    if confirm != name:
        raise InvalidRequestError("confirmation mismatch: POST {'confirm': '<metric name>'}")
    with project.lock:
        entry = project.find_metric(name)
        if entry is None:
            raise NotFoundError(f"unknown metric: {name}")
        _refuse_while_tuning(
            jobs,
            name,
            lambda n: f"a tuner for {n} is running — close it first "
            "(its Apply would re-create the file)",
        )
        archived = delete_metric_file(
            project_root=project.project_root, path=project.abs_path(entry[0])
        )
        project.replace_metrics([(p, c) for p, c in project.metrics if c.name != name])
    project.emit(
        ActionEvent("metric_delete", project.name, actor, name, {"archived": str(archived)})
    )
    return {
        "name": name,
        "archived": str(archived),
        "note": (
            "the YAML file was archived and removed; rows in the _dtk_* tables "
            "remain until `dtk clean`"
        ),
    }

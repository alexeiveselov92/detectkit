"""The write side of ``dtk serve``: per-project jobs, their persistence, the audit log.

Only built with ``--enable-writes``. For each project it keeps a
:class:`~detectkit.control.jobs.JobManager` (so one pipeline job runs per project
at a time; the spawned command's own pipeline lock also holds across replicas),
writes every job's state to ``_dtk_jobs`` — at spawn, every few seconds while it
runs, and once it ends — so ``get_job`` answers from any replica and history
survives a restart, and appends one ``_dtk_audit_log`` row per write-tool call:
allowed, denied or failed.

Persistence is best effort: a state-database hiccup while writing a job or audit
row is logged and never kills the job or the request.
"""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from detectkit.control.actor import Actor
from detectkit.control.confirm import Confirmer
from detectkit.control.jobs import Job, JobManager
from detectkit.control.project import ProjectHandle
from detectkit.control.registry import ProjectRegistry
from detectkit.control.roles import RoleBook
from detectkit.utils.datetime_utils import now_utc_naive

LOG_TAIL_LINES = 200
FLUSH_SECONDS = 3.0


def _dt(ms: int | None) -> datetime | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).replace(tzinfo=None)


@dataclass
class ProjectRuntime:
    """One project's write-side state on this replica."""

    handle: ProjectHandle
    jobs: JobManager = field(default_factory=JobManager)
    # job_id -> (job, actor) for jobs whose final state isn't persisted yet
    tracked: dict[str, tuple[Job, Actor]] = field(default_factory=dict)
    tracked_lock: threading.Lock = field(default_factory=threading.Lock)


class Platform:
    """Write-side services shared by every write tool."""

    def __init__(
        self,
        registry: ProjectRegistry,
        *,
        roles: RoleBook,
        confirmer: Confirmer,
        log: Callable[[str], None],
        flush_seconds: float = FLUSH_SECONDS,
        config_store: Any = None,
    ) -> None:
        self.registry = registry
        self.config_store = config_store  # a control.proposals.ConfigStore, or None
        self.roles = roles
        self.confirmer = confirmer
        self._log = log
        self._runtimes = {h.name: ProjectRuntime(handle=h) for h in registry.handles}
        self._flush_seconds = flush_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ── set-up / tear-down ───────────────────────────────────────────────

    def prepare(self) -> None:
        """Create the platform tables in every project's state database."""
        for rt in self._runtimes.values():
            internal = rt.handle.require_internal()
            with rt.handle.lock:
                internal.ensure_platform_tables()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="dtk-serve-jobs", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._flush_seconds + 5)
        for rt in self._runtimes.values():
            rt.jobs.shutdown()
        self.flush()

    # ── lookups ──────────────────────────────────────────────────────────

    def runtime(self, project: str | None) -> ProjectRuntime:
        return self._runtimes[self.registry.get(project).name]

    def jobs_for(self, handle: ProjectHandle) -> JobManager:
        return self._runtimes[handle.name].jobs

    # ── audit ────────────────────────────────────────────────────────────

    def audit(
        self,
        rt: ProjectRuntime,
        actor: Actor,
        action: str,
        *,
        target: str | None,
        params: dict[str, Any],
        result: str,
        detail: str | None = None,
        job_id: str | None = None,
    ) -> None:
        self._log(
            f"  [serve] audit {action} project={rt.handle.name} actor={actor.identity or 'anonymous'} "
            f"target={target or '-'} result={result}" + (f" job={job_id}" if job_id else "")
        )
        try:
            internal = rt.handle.require_internal()
            with rt.handle.lock:
                internal.record_audit(
                    actor=actor.identity,
                    via=actor.via,
                    action=action,
                    target=target,
                    params=params,
                    result=result,
                    detail=detail,
                    job_id=job_id,
                )
        except Exception as exc:  # noqa: BLE001 - never fail the request on the audit write
            self._log(f"  [serve] audit write failed ({rt.handle.name}): {exc}")

    # ── jobs ─────────────────────────────────────────────────────────────

    def track(self, rt: ProjectRuntime, job: Job, actor: Actor) -> None:
        """Start persisting *job*; its first row is written before this returns."""
        with rt.tracked_lock:
            rt.tracked[job.id] = (job, actor)
        self._save(rt, job, actor)

    def _save(self, rt: ProjectRuntime, job: Job, actor: Actor) -> bool:
        with job.lock:
            status = job.status
            tail = "\n".join(job.lines[-LOG_TAIL_LINES:])
            returncode = job.returncode
            finished = job.finished_at
            result = job.result
        try:
            internal = rt.handle.require_internal()
            with rt.handle.lock:
                internal.save_job(
                    job_id=job.id,
                    kind=job.kind,
                    label=job.label,
                    actor=actor.identity,
                    via=actor.via,
                    status=status,
                    exit_code=returncode,
                    log_tail=tail,
                    started_at=_dt(job.started_at) or now_utc_naive(),
                    finished_at=_dt(finished),
                    result=result,
                )
        except Exception as exc:  # noqa: BLE001 - the job keeps running; retried next flush
            self._log(f"  [serve] job write failed ({rt.handle.name} {job.id}): {exc}")
            return False
        return status != "running"

    def flush(self) -> None:
        """Persist every tracked job's current state; forget the ones that ended."""
        for rt in self._runtimes.values():
            with rt.tracked_lock:
                items = list(rt.tracked.items())
            for job_id, (job, actor) in items:
                if self._save(rt, job, actor):
                    with rt.tracked_lock:
                        rt.tracked.pop(job_id, None)

    def _loop(self) -> None:
        while not self._stop.wait(self._flush_seconds):
            self.flush()

    def job_view(self, rt: ProjectRuntime, job_id: str, tail: int) -> dict[str, Any] | None:
        """One job: live from this replica when it runs here, else from ``_dtk_jobs``."""
        job = rt.jobs.get(job_id)
        if job is not None:
            snap = rt.jobs.snapshot(job, 0)
            with job.lock:
                started, finished = job.started_at, job.finished_at
            with rt.tracked_lock:
                tracked = rt.tracked.get(job.id)
            return {
                "job_id": job.id,
                "project": rt.handle.name,
                "kind": job.kind,
                "label": job.label,
                "actor": tracked[1].identity if tracked else None,
                "status": snap["status"],
                "exit_code": snap["returncode"],
                "started_at": _iso(_dt(started)),
                "finished_at": _iso(_dt(finished)),
                "log_tail": snap["lines"][-tail:] if tail > 0 else [],
                "result": snap["result"],
            }
        internal = rt.handle.require_internal()
        with rt.handle.lock:
            row = internal.get_job_record(job_id)
        return None if row is None else _row_view(rt.handle.name, row, tail)

    def list_jobs(self, rt: ProjectRuntime, limit: int) -> list[dict[str, Any]]:
        self.flush()  # so this replica's running jobs show their latest state
        internal = rt.handle.require_internal()
        with rt.handle.lock:
            rows = internal.list_job_records(limit)
        out = []
        for row in rows:
            view = _row_view(rt.handle.name, row, 0)
            view["has_result"] = view.pop("result") is not None  # get_job returns it
            out.append(view)
        return out


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return str(value)


def _row_view(project: str, row: dict[str, Any], tail: int) -> dict[str, Any]:
    lines = str(row.get("log_tail") or "").splitlines()
    return {
        "job_id": row["job_id"],
        "project": project,
        "kind": row.get("kind"),
        "label": row.get("label"),
        "actor": row.get("actor"),
        "status": row.get("status"),
        "exit_code": row.get("exit_code"),
        "started_at": _iso(row.get("started_at")),
        "finished_at": _iso(row.get("finished_at")),
        "log_tail": lines[-tail:] if tail > 0 else [],
        "result": _parse_result(row.get("result_json")),
    }


def _parse_result(raw: Any) -> Any:
    if raw in (None, ""):
        return None
    try:
        return json.loads(str(raw))
    except ValueError:
        return None


def new_confirm_secret() -> str:
    """A per-process secret, for an unauthenticated local trial (single replica)."""
    return secrets.token_hex(32)

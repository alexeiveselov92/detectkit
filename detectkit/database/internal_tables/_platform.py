"""Platform mixin: ``_dtk_jobs`` + ``_dtk_audit_log`` (hosted ``dtk serve`` only).

These tables belong to the hosted platform, not the pipeline: they are created
by :meth:`ensure_platform_tables`, which only ``dtk serve`` with writes enabled
calls — :meth:`ensure_tables` never touches them. Backend-agnostic like every
other mixin: writes go through ``insert_batch``, reads through ``execute_query``
with ``final_modifier`` (jobs are version-keyed rows rewritten as they progress).
"""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

import numpy as np

from detectkit.database.internal_tables._base import _InternalTablesBase
from detectkit.database.tables import PLATFORM_TABLES, TABLE_AUDIT_LOG, TABLE_JOBS
from detectkit.utils.datetime_utils import now_utc_naive
from detectkit.utils.json_utils import json_dumps_sorted


def _ts(value: datetime | None) -> np.ndarray:
    return np.array([value], dtype="datetime64[ms]") if value is not None else np.array([None])


class _PlatformMixin(_InternalTablesBase):
    def ensure_platform_tables(self) -> None:
        """Create the platform tables that don't exist yet (idempotent)."""
        for table_name, model_factory in PLATFORM_TABLES.items():
            full_table_name = self._manager.get_full_table_name(table_name, use_internal=True)
            table_model = model_factory()
            self._manager.register_table(full_table_name, table_model)
            if not self._manager.table_exists(table_name, schema=self._manager.internal_location):
                self._manager.create_table(full_table_name, table_model, if_not_exists=True)

    def record_audit(
        self,
        *,
        actor: str | None,
        via: str,
        action: str,
        target: str | None,
        params: Any,
        result: str,
        detail: str | None = None,
        job_id: str | None = None,
    ) -> str:
        """Append one audit row; returns its ``audit_id``."""
        audit_id = secrets.token_hex(8)
        full_table_name = self._manager.get_full_table_name(TABLE_AUDIT_LOG, use_internal=True)
        data = {
            "audit_id": np.array([audit_id], dtype=object),
            "created_at": _ts(now_utc_naive()),
            "actor": np.array([actor], dtype=object),
            "via": np.array([via], dtype=object),
            "action": np.array([action], dtype=object),
            "target": np.array([target], dtype=object),
            "params_json": np.array([json_dumps_sorted(params)], dtype=object),
            "result": np.array([result], dtype=object),
            "detail": np.array([detail], dtype=object),
            "job_id": np.array([job_id], dtype=object),
        }
        self._manager.insert_batch(full_table_name, data, conflict_strategy="ignore")
        return audit_id

    def save_job(
        self,
        *,
        job_id: str,
        kind: str,
        label: str,
        actor: str | None,
        via: str,
        status: str,
        exit_code: int | None,
        log_tail: str,
        started_at: datetime,
        finished_at: datetime | None,
        result: Any = None,
    ) -> int:
        """Write the job's current state (a newer ``updated_at`` supersedes older rows)."""
        full_table_name = self._manager.get_full_table_name(TABLE_JOBS, use_internal=True)
        data = {
            "job_id": np.array([job_id], dtype=object),
            "kind": np.array([kind], dtype=object),
            "label": np.array([label], dtype=object),
            "actor": np.array([actor], dtype=object),
            "via": np.array([via], dtype=object),
            "status": np.array([status], dtype=object),
            "exit_code": (
                np.array([exit_code], dtype=np.int32) if exit_code is not None else np.array([None])
            ),
            "log_tail": np.array([log_tail], dtype=object),
            "result_json": np.array(
                [None if result is None else json_dumps_sorted(result)], dtype=object
            ),
            "started_at": _ts(started_at),
            "finished_at": _ts(finished_at),
            "updated_at": _ts(now_utc_naive()),
        }
        return self._manager.insert_batch(full_table_name, data, conflict_strategy="ignore")

    def get_job_record(self, job_id: str) -> dict[str, Any] | None:
        """The latest state of one job, or ``None``."""
        full_table_name = self._manager.get_full_table_name(TABLE_JOBS, use_internal=True)
        rows = self._manager.execute_query(
            f"SELECT * FROM {full_table_name}{self._manager.final_modifier} "
            "WHERE job_id = %(job_id)s ORDER BY updated_at DESC LIMIT 1",
            {"job_id": job_id},
        )
        return rows[0] if rows else None

    def list_job_records(self, limit: int) -> list[dict[str, Any]]:
        """The most recently started jobs, newest first (latest state of each)."""
        full_table_name = self._manager.get_full_table_name(TABLE_JOBS, use_internal=True)
        rows = self._manager.execute_query(
            f"SELECT * FROM {full_table_name}{self._manager.final_modifier} "
            f"ORDER BY started_at DESC, updated_at DESC LIMIT {int(limit) * 2}",
            None,
        )
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:  # SQL backends upsert in place; ClickHouse FINAL dedups — belt and braces
            current = latest.get(row["job_id"])
            if current is None or row["updated_at"] > current["updated_at"]:
                latest[row["job_id"]] = row
        ordered = sorted(latest.values(), key=lambda r: r["started_at"], reverse=True)
        return ordered[:limit]

    def list_audit_records(self, limit: int) -> list[dict[str, Any]]:
        """The most recent audit rows, newest first."""
        full_table_name = self._manager.get_full_table_name(TABLE_AUDIT_LOG, use_internal=True)
        rows = self._manager.execute_query(
            f"SELECT * FROM {full_table_name} ORDER BY created_at DESC LIMIT {int(limit)}", None
        )
        return rows

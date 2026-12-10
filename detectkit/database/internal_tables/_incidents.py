"""Incident-state mixin: ``_dtk_incident_state`` (RFC 0002 phase 4b).

The table belongs to alert grouping, not the core pipeline: :meth:`ensure_incident_table`
is called only when ``correlation.alert_grouping`` is set and a run's alert step runs;
:meth:`ensure_tables` never creates it. Every reader checks
:meth:`incident_table_exists` first and treats a missing table as "no incidents".
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import numpy as np

from detectkit.database.internal_tables._base import _InternalTablesBase
from detectkit.database.tables import TABLE_INCIDENT_STATE, get_incident_state_table_model
from detectkit.utils.datetime_utils import now_utc_naive, to_naive_utc


def _ts(value: datetime | None) -> np.ndarray:
    return np.array([value], dtype="datetime64[ms]") if value is not None else np.array([None])


def _naive(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, np.datetime64):
        value = value.astype("datetime64[ms]").astype(datetime)
    return to_naive_utc(value)


def decode_incident(row: dict[str, Any]) -> dict[str, Any]:
    """A stored row with its times naive-UTC and ``members`` parsed from JSON."""
    out = dict(row)
    for key in ("opened_at", "last_activity_at", "closed_at", "updated_at"):
        out[key] = _naive(row.get(key))
    raw = row.get("members_json") or "{}"
    out["members"] = json.loads(raw) if isinstance(raw, str) else dict(raw)
    out.pop("members_json", None)
    return out


def _latest_versions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One decoded row per incident, its newest version (FINAL dedups on ClickHouse)."""
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        inc = decode_incident(row)
        prev = latest.get(inc["incident_id"])
        if prev is None or (inc["updated_at"] or datetime.min) >= (
            prev["updated_at"] or datetime.min
        ):
            latest[inc["incident_id"]] = inc
    return list(latest.values())


class _IncidentsMixin(_InternalTablesBase):
    def _incidents_full_name(self) -> str:
        return self._manager.get_full_table_name(TABLE_INCIDENT_STATE, use_internal=True)

    def incident_table_exists(self) -> bool:
        return bool(
            self._manager.table_exists(TABLE_INCIDENT_STATE, schema=self._manager.internal_location)
        )

    def ensure_incident_table(self) -> None:
        """Create ``_dtk_incident_state`` if it doesn't exist yet (idempotent)."""
        full_table_name = self._incidents_full_name()
        table_model = get_incident_state_table_model()
        self._manager.register_table(full_table_name, table_model)
        if not self.incident_table_exists():
            self._manager.create_table(full_table_name, table_model, if_not_exists=True)

    def _select_incidents(self, where: str = "", params: dict[str, Any] | None = None) -> list:
        rows = self._manager.execute_query(
            f"SELECT * FROM {self._incidents_full_name()}{self._manager.final_modifier}"
            + (f" WHERE {where}" if where else ""),
            params,
        )
        return _latest_versions(list(rows or []))

    def latest_incident(self, family: str, channel: str) -> dict[str, Any] | None:
        """The most recently opened incident of *family* on *channel*, or ``None``."""
        if not self.incident_table_exists():
            return None
        found = self._select_incidents(
            "family = %(family)s AND channel = %(channel)s",
            {"family": family, "channel": channel},
        )
        if not found:
            return None
        return max(found, key=lambda inc: (inc["opened_at"] or datetime.min, inc["incident_id"]))

    def save_incident(self, incident: dict[str, Any]) -> int:
        """Write the incident's current state (a newer ``updated_at`` supersedes)."""
        data = {
            "incident_id": np.array([incident["incident_id"]], dtype=object),
            "family": np.array([incident["family"]], dtype=object),
            "channel": np.array([incident["channel"]], dtype=object),
            "lead_metric": np.array([incident["lead_metric"]], dtype=object),
            "status": np.array([incident["status"]], dtype=object),
            "opened_at": _ts(incident["opened_at"]),
            "last_activity_at": _ts(incident["last_activity_at"]),
            "closed_at": _ts(incident.get("closed_at")),
            "members_json": np.array(
                [json.dumps(incident["members"], sort_keys=True, default=str)], dtype=object
            ),
            "updated_at": _ts(now_utc_naive()),
        }
        return self._manager.insert_batch(
            self._incidents_full_name(), data, conflict_strategy="ignore"
        )

    def list_incident_records(self) -> list[dict[str, Any]]:
        """Every incident (latest version), newest opened first; ``[]`` without the table."""
        if not self.incident_table_exists():
            return []
        found = self._select_incidents()
        return sorted(
            found,
            key=lambda inc: (inc["opened_at"] or datetime.min, inc["incident_id"]),
            reverse=True,
        )

    def _incidents_with(self, metric_name: str) -> list[dict[str, Any]]:
        return [inc for inc in self.list_incident_records() if metric_name in inc["members"]]

    def count_metric_incidents(self, metric_name: str) -> int:
        """Incidents naming *metric_name* as a member (``dtk clean``'s dry-run report)."""
        return len(self._incidents_with(metric_name))

    def purge_metric_incidents(self, metric_name: str) -> None:
        """Drop *metric_name* from every incident; delete an incident left with none."""
        for inc in self._incidents_with(metric_name):
            members = {k: v for k, v in inc["members"].items() if k != metric_name}
            if members:
                self.save_incident({**inc, "members": members})
            else:
                self._manager.delete_rows(
                    self._incidents_full_name(),
                    "incident_id = %(i)s",
                    {"i": inc["incident_id"]},
                    sync=True,
                )

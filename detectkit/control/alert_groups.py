"""Reads over ``_dtk_incident_state`` (RFC 0002 phase 4c).

An **alert group** is what the alert-grouping flush (phase 4b) followed across runs:
the grouped alerts of one lineage family on one channel, from the message that
opened it, through its follow-ups, to the incident recovery (or silent expiry). The
tool names say "alert group", not "incident", because ``get_incidents`` already
means the ``dtk tune`` labels.

Read-only, like every query here: a project without ``correlation.alert_grouping``
has no table and lists nothing.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from detectkit.control.errors import InvalidRequestError, NotFoundError
from detectkit.control.overview import ALL_WINDOW_PRESETS, WINDOW_PRESETS
from detectkit.control.project import ProjectHandle
from detectkit.control.serialize import clamp_limit, to_iso
from detectkit.utils.datetime_utils import now_utc_naive

_DEFAULT_LIMIT = 50
_HARD_CAP = 500
_STATUSES = frozenset({"open", "resolved", "expired"})


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _records(project: ProjectHandle) -> list[dict[str, Any]]:
    internal = project.require_internal()
    with project.lock:
        return internal.list_incident_records()


def alert_group_public(inc: dict[str, Any], scope: set[str] | None = None) -> dict[str, Any]:
    """One stored incident as JSON-safe output; members outside *scope* are counted only."""
    members = []
    hidden = 0
    for name in sorted(inc["members"]):
        if scope is not None and name not in scope:
            hidden += 1
            continue
        m = inc["members"][name]
        members.append(
            {
                "metric": name,
                "first_alert": to_iso(_parse_ts(m.get("first_alert"))),
                "last_alert": to_iso(_parse_ts(m.get("last_alert"))),
                "recovered_at": to_iso(_parse_ts(m.get("recovered_at"))),
                "recovered": bool(m.get("recovered_at")),
            }
        )
    end = inc.get("closed_at") or now_utc_naive()
    opened = inc.get("opened_at")
    return {
        "group_id": inc["incident_id"],
        "family": inc["family"],
        "channel": inc["channel"],
        "lead_metric": inc["lead_metric"],
        "status": inc["status"],
        "opened_at": to_iso(opened),
        "last_activity_at": to_iso(inc.get("last_activity_at")),
        "closed_at": to_iso(inc.get("closed_at")),
        "duration_seconds": (
            round((end - opened).total_seconds()) if isinstance(opened, datetime) else None
        ),
        "member_count": len(inc["members"]),
        "still_anomalous": sum(1 for m in inc["members"].values() if not m.get("recovered_at")),
        "members": members,
        "members_out_of_scope": hidden,
    }


def _in_scope(project: ProjectHandle, inc: dict[str, Any]) -> bool:
    return any(name in project.metrics_by_name for name in inc["members"])


def list_alert_groups(
    project: ProjectHandle,
    window: str = "7d",
    status: str | None = None,
    family: str | None = None,
    limit: int = _DEFAULT_LIMIT,
) -> dict[str, Any]:
    """Alert groups active within *window*, newest opened first."""
    if window not in ALL_WINDOW_PRESETS:
        allowed = ", ".join(sorted(ALL_WINDOW_PRESETS))
        raise InvalidRequestError(f"Unknown window {window!r}. Choose one of: {allowed}.")
    if status is not None and status not in _STATUSES:
        raise InvalidRequestError(
            f"Unknown status {status!r}. Choose one of: {', '.join(sorted(_STATUSES))}."
        )
    since = None if window == "all" else now_utc_naive() - timedelta(days=WINDOW_PRESETS[window])
    groups = [
        inc
        for inc in _records(project)
        if _in_scope(project, inc)
        and (status is None or inc["status"] == status)
        and (family is None or inc["family"] == family)
        and (since is None or (inc.get("last_activity_at") or datetime.min) >= since)
    ]
    effective = clamp_limit(limit, default=_DEFAULT_LIMIT, hard_cap=_HARD_CAP)
    scope = set(project.metrics_by_name)
    return {
        "window": window,
        "status": status,
        "family": family,
        "groups_total": len(groups),
        "returned": min(len(groups), effective),
        "open": sum(1 for g in groups if g["status"] == "open"),
        "groups": [alert_group_public(g, scope) for g in groups[:effective]],
    }


def get_alert_group(project: ProjectHandle, group_id: str) -> dict[str, Any]:
    """One alert group by its id (``group_id`` from ``list_alert_groups`` or ``--json``)."""
    for inc in _records(project):
        if inc["incident_id"] == group_id and _in_scope(project, inc):
            return alert_group_public(inc, set(project.metrics_by_name))
    raise NotFoundError(
        f"no alert group {group_id!r}. Ids come from list_alert_groups or from "
        "`dtk run --json` (alert_groups[].incident_id)."
    )


def groups_for_event(
    records: list[dict[str, Any]], members: set[str], start: datetime, end: datetime
) -> list[str]:
    """Ids of the alert groups that overlap an anomaly event in time and share a member."""
    out = []
    for inc in records:
        if not members & set(inc["members"]):
            continue
        opened = inc.get("opened_at")
        closed = inc.get("closed_at") or now_utc_naive()
        if opened is not None and opened <= end and closed >= start:
            out.append(inc["incident_id"])
    return sorted(set(out))

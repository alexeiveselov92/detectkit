"""The 10 read-only MCP tools — thin wrappers over :mod:`detectkit.control.queries`.

Each tool is the control layer's agent-facing read of the same name, called on
the server's :class:`~detectkit.mcp.context.McpContext` (a
:class:`~detectkit.control.project.ProjectHandle`). The only thing added here is
the error contract: an expected :class:`~detectkit.control.errors.ControlError`
(unknown metric, bad window, malformed timestamp, no data yet) is re-raised as
:class:`~detectkit.mcp.errors.McpProjectError` with the same message, which the
MCP client renders as a tool error. None of this imports the ``mcp`` SDK, so
the tools are unit-testable as plain functions; :mod:`detectkit.mcp.server`
attaches the user-facing descriptions.

**Session scope.** Every tool naming a metric goes through
``ProjectHandle.require_metric`` — a name outside the startup ``--select`` is
refused, never widened; ``list_metrics`` / ``get_project_status`` intersect
their own selector with that scope.

**Excluded by design**: this module has zero write paths — no applied configs,
no metric-file changes, no jobs, no labels, no ``ensure_tables()``. The control
layer's actions are never reachable from stdio ``dtk mcp``.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any, TypeVar, cast

from detectkit.control import queries as _q
from detectkit.control.errors import ControlError
from detectkit.mcp.errors import McpProjectError

_F = TypeVar("_F", bound=Callable[..., dict[str, Any]])


def _tool(fn: _F) -> _F:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except ControlError as exc:
            raise McpProjectError(str(exc)) from exc

    return cast(_F, wrapper)


list_metrics = _tool(_q.list_metrics)
get_metric = _tool(_q.get_metric)
get_metric_status = _tool(_q.get_metric_status)
get_project_status = _tool(_q.get_project_status)
query_datapoints = _tool(_q.query_datapoints)
query_detections = _tool(_q.query_detections)
replay_alerts = _tool(_q.replay_alerts)
get_autotune_history = _tool(_q.get_autotune_history)
get_incidents = _tool(_q.get_incidents)
get_related_metrics = _tool(_q.get_related_metrics)
list_anomaly_events = _tool(_q.list_anomaly_events)
get_anomaly_event = _tool(_q.get_anomaly_event)
list_alert_groups = _tool(_q.list_alert_groups)
get_alert_group = _tool(_q.get_alert_group)
get_server_info = _tool(_q.get_server_info)

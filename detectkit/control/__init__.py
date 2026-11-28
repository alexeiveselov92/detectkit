"""The control layer: every read and every mutation, behind one seam.

``dtk ui`` and ``dtk mcp`` are *doors*: they parse a request, call this layer,
and render the answer for their surface (an HTTP response, an MCP tool result).
The hosted ``dtk serve`` (RFC 0001) is a third door over the same calls, so a
person in the browser and an agent through an MCP gateway hit the same
validation, the same refusals and — from phase 3 — the same audit trail.

- ``project.py`` — :class:`ProjectHandle` (one project's config, in-scope
  metrics, state manager and lock) and :func:`load_project` (a read-only open).
- ``queries.py`` — the reads: agent-facing JSON (``list_metrics`` …) and the
  cockpit payloads (``overview``, ``metric_stats``, ``clean_preview`` …).
- ``actions.py`` — the mutations, each taking an :class:`Actor`: pipeline jobs
  (spawning the real ``dtk`` CLI) and metric-file create/update/delete.
- ``actor.py`` / ``errors.py`` — who acted, and the typed expected failures.
- ``jobs.py`` / ``commands.py`` — the subprocess registry and the argv it runs.
- ``metric_files.py`` / ``drafts.py`` — the metric-YAML write seam and the
  editor's project-free helpers.
- ``overview.py`` / ``serialize.py`` — the overview-row builder and the
  JSON-safe conversions the queries share.

The pipeline (load/detect/alert) never imports this package.
"""

from detectkit.control.actor import Actor
from detectkit.control.errors import (
    ConflictError,
    ControlError,
    InvalidRequestError,
    NotFoundError,
    NotReadyError,
)
from detectkit.control.project import ProjectHandle, load_project

__all__ = [
    "Actor",
    "ConflictError",
    "ControlError",
    "InvalidRequestError",
    "NotFoundError",
    "NotReadyError",
    "ProjectHandle",
    "load_project",
]

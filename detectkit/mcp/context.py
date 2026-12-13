"""Project resolution + a long-lived read-only context for the MCP server.

An MCP client (a desktop app, an IDE extension, a cloud agent) launches
``dtk mcp`` with **no working directory guarantee** — its config passes an
absolute command + args, never a ``cwd``. So project discovery cannot rely on
``Path.cwd()`` alone the way every other ``dtk`` command does; see
:func:`resolve_project_dir`.

:class:`McpContext` is built once at server startup (mirroring ``dtk run``'s
build order in ``cli/commands/run.py`` — project config → metric selection →
``profiles.yml`` → database manager → :class:`InternalTablesManager`) and then
read by every tool call for the life of the process. Two read-only-specific
deviations from that build order:

- **No** ``internal_manager.ensure_tables()`` call — a read-only server must
  never create schema/DDL. Table presence is probed at
  start (:data:`McpContext.tables_ready`) and again on use until the tables are
  there (``ProjectHandle.refresh_ready``), so tools fail with a clear "no data
  yet" message instead of a raw driver error, and pick up the first ``dtk run``
  without a restart. The database manager itself is
  built with ``ensure_locations=False`` (:meth:`ProfileConfig.create_manager`)
  so even *connecting* can't create a database/schema — every backend
  constructor otherwise does that as a side effect. For a file-backed DuckDB
  profile that forces a read-only attach, and a missing state file (no
  ``dtk run`` yet) then fails to attach at all; that one specific failure is
  caught and degraded into a manager-unavailable :class:`McpContext`
  (``internal=None``, ``tables_ready=False``) instead of a hard startup
  error — see :func:`_is_duckdb_missing_state_file`.
- **Session scoping.** The server's ``--select`` selector is not just a
  default — every tool that takes a metric name refuses one outside this set
  (``ProjectHandle.require_metric``), and ``list_metrics``/
  ``get_project_status`` intersect their own selector against it. This is a
  deliberate access-control boundary: whoever launches the server (an
  operator, an MCP client config) decides which metrics an agent may read,
  independent of what a full ``dtk run --select "*"`` would touch.

A single :class:`threading.Lock` (``McpContext.lock``) serializes every
DB-touching tool call, mirroring ``detectkit/ui/server.py``'s ``db_lock``
rationale: the underlying manager holds one connection.
"""

from __future__ import annotations

import os
from pathlib import Path

from detectkit.control.errors import ControlError
from detectkit.control.project import (
    ProjectHandle,
    is_duckdb_missing_state_file,
    load_project,
    resolve_duckdb_path,
)
from detectkit.mcp.errors import McpProjectError

_PROJECT_MARKER = "detectkit_project.yml"
_ENV_PROJECT_DIR = "DETECTKIT_PROJECT_DIR"
_MAX_UPWARD_LEVELS = 10


def _search_upward(start: Path) -> Path | None:
    """Walk *start* and its parents (up to :data:`_MAX_UPWARD_LEVELS`) for the marker file."""
    current = start
    for _ in range(_MAX_UPWARD_LEVELS):
        if (current / _PROJECT_MARKER).exists():
            return current
        if current.parent == current:
            break
        current = current.parent
    return None


def resolve_project_dir(project_dir_flag: str | None) -> Path:
    """Resolve the project root, in order: ``--project-dir`` -> ``$DETECTKIT_PROJECT_DIR`` -> cwd.

    Each mechanism searches upward from its starting directory for
    ``detectkit_project.yml`` (so pointing at a subdirectory of the project
    still resolves). Raises :class:`McpProjectError` naming all three
    mechanisms when none resolves — the MCP client passes no ``cwd``, so a
    silent cwd-only fallback would leave the server unable to find the
    project with no actionable error.
    """
    if project_dir_flag:
        start = Path(project_dir_flag).expanduser().resolve()
        found = _search_upward(start)
        if found is None:
            raise McpProjectError(
                f"--project-dir {project_dir_flag!r} is not a detectkit project "
                f"(no {_PROJECT_MARKER} found searching upward from {start})."
            )
        return found

    env_dir = os.environ.get(_ENV_PROJECT_DIR)
    if env_dir:
        start = Path(env_dir).expanduser().resolve()
        found = _search_upward(start)
        if found is None:
            raise McpProjectError(
                f"${_ENV_PROJECT_DIR}={env_dir!r} is not a detectkit project "
                f"(no {_PROJECT_MARKER} found searching upward from {start})."
            )
        return found

    found = _search_upward(Path.cwd())
    if found is None:
        raise McpProjectError(
            "Could not find a detectkit project. Tried, in order: "
            "1) the --project-dir flag (not given), "
            f"2) the ${_ENV_PROJECT_DIR} environment variable (not set), "
            f"3) searching upward from the current directory ({Path.cwd()}) for "
            f"{_PROJECT_MARKER}. Pass --project-dir, set ${_ENV_PROJECT_DIR}, or "
            "launch the server with a cwd inside a detectkit project."
        )
    return found


# The context IS the control layer's project handle: one long-lived, read-only
# handle per server (see the module docstring for what "read-only" enforces).
McpContext = ProjectHandle

# Kept under their historical names for callers and tests.
_resolve_duckdb_path = resolve_duckdb_path
_is_duckdb_missing_state_file = is_duckdb_missing_state_file


def build_context(
    *,
    project_dir: str | None,
    selector: str,
    profile: str | None,
) -> McpContext:
    """Resolve the project and open it as a long-lived, read-only handle.

    Project discovery is MCP-specific (``--project-dir`` → ``$DETECTKIT_PROJECT_DIR``
    → cwd, see :func:`resolve_project_dir`); the open itself is the control
    layer's :func:`~detectkit.control.project.load_project` — no ``ensure_tables()``,
    a manager built with ``ensure_locations=False``, and a missing DuckDB state
    file degraded to a manager-unavailable handle. Every failure surfaces as
    :class:`McpProjectError` (the CLI maps it to a friendly exit).
    """
    project_root = resolve_project_dir(project_dir)
    try:
        return load_project(project_root=project_root, selector=selector, profile=profile)
    except ControlError as exc:
        raise McpProjectError(str(exc)) from exc

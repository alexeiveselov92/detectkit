"""FastMCP server wiring for ``dtk mcp`` — a READ-ONLY window over a detectkit project.

Isolation: nothing in the load/detect/alert pipeline imports this module (or
anything under :mod:`detectkit.mcp`). The ``mcp`` SDK import is **guarded** —
:func:`_fastmcp_class` imports it lazily, inside a function, and raises
:class:`~detectkit.mcp.errors.McpDependencyMissing` with an actionable message
when the optional ``[mcp]`` extra isn't installed (mirroring
``detectkit.semantic.query_gen._sqlglot``'s lazy-sqlglot pattern for the
``[osi]`` extra). This module itself can always be imported — only *building*
or *running* the server needs the SDK. Pin: ``mcp>=1.27,<2`` (SDK v2 renames
``FastMCP`` to ``MCPServer`` — a migration point, not a drop-in).

**The 15 tools** (registered by :func:`build_server`) are thin closures over
the plain functions in :mod:`detectkit.mcp.tools`, described by the shared
:data:`~detectkit.mcp.descriptions.TOOL_DESCRIPTIONS` — see the tools module's
docstring for the session-scope and read-only-exclusion contract shared by
all of them. Every tool call is serialized by ``McpContext.lock`` (one DB
connection, mirroring ``detectkit/ui/server.py``'s ``db_lock``).

**Excluded by design** — this server contains zero write paths: applying a
tuned config (``dtk tune``'s ``/apply``), the ``dtk ui`` metric-file CRUD,
job/subprocess spawning, writing incident labels (``dtk tune``'s
``/labels``), any ``save_*``/``delete_*`` internal-table call, and
``ensure_tables()`` (DDL). A tool that would need data that isn't there yet
returns a clear "no data yet — run `dtk run` first" error instead of
creating it.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

from detectkit.mcp import tools as _tools
from detectkit.mcp.context import McpContext, build_context
from detectkit.mcp.descriptions import KNOWLEDGE_DESCRIPTIONS, TOOL_DESCRIPTIONS
from detectkit.mcp.errors import McpDependencyMissing, McpError, McpProjectError

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP


def _fastmcp_class() -> type[FastMCP]:
    """Import :class:`FastMCP` lazily, raising a friendly error when the SDK is absent."""
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: PLC0415
    except ImportError as exc:
        raise McpDependencyMissing(
            "MCP server needs the mcp package — install the extra: " "pip install 'detectkit[mcp]'"
        ) from exc
    return FastMCP


def build_server(ctx: McpContext | None, unavailable: str | None = None) -> FastMCP:
    """Build a :class:`FastMCP` server: the knowledge tools plus the 15 read tools.

    *ctx* ``None`` is the project-less server (RFC 0005): the guides, the workflow
    prompts and ``validate_metric`` work, and every data tool answers *unavailable*
    (why there is no project) as its error. Raises
    :class:`~detectkit.mcp.errors.McpDependencyMissing` if the ``mcp`` SDK isn't
    installed.
    """
    from detectkit import agent  # noqa: PLC0415
    from detectkit.mcp.knowledge import register_knowledge  # noqa: PLC0415

    fastmcp_cls = _fastmcp_class()
    mcp_server = fastmcp_cls(name="detectkit", instructions=agent.instructions())
    register_knowledge(mcp_server, KNOWLEDGE_DESCRIPTIONS)
    if ctx is None:
        _register_unavailable(mcp_server, unavailable or "No detectkit project is open.")
        return mcp_server

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["list_metrics"])
    def list_metrics(selector: str = "*") -> dict[str, Any]:
        return _tools.list_metrics(ctx, selector)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_metric"])
    def get_metric(name: str) -> dict[str, Any]:
        return _tools.get_metric(ctx, name)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_metric_status"])
    def get_metric_status(name: str, window: str = "7d") -> dict[str, Any]:
        return _tools.get_metric_status(ctx, name, window)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_project_status"])
    def get_project_status(
        window: str = "7d", selector: str = "*", limit: int = 50
    ) -> dict[str, Any]:
        return _tools.get_project_status(ctx, window, selector, limit)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["query_datapoints"])
    def query_datapoints(
        metric: str,
        from_ts: str | None = None,
        to_ts: str | None = None,
        limit: int = 1000,
    ) -> dict[str, Any]:
        return _tools.query_datapoints(ctx, metric, from_ts, to_ts, limit)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["query_detections"])
    def query_detections(
        metric: str,
        detector_id: str | None = None,
        from_ts: str | None = None,
        to_ts: str | None = None,
        anomalies_only: bool = False,
        limit: int = 1000,
    ) -> dict[str, Any]:
        return _tools.query_detections(
            ctx, metric, detector_id, from_ts, to_ts, anomalies_only, limit
        )

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["replay_alerts"])
    def replay_alerts(
        metric: str, from_ts: str | None = None, to_ts: str | None = None
    ) -> dict[str, Any]:
        return _tools.replay_alerts(ctx, metric, from_ts, to_ts)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_autotune_history"])
    def get_autotune_history(
        metric: str, limit: int = 5, include_decision_log: bool = False
    ) -> dict[str, Any]:
        return _tools.get_autotune_history(ctx, metric, limit, include_decision_log)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_incidents"])
    def get_incidents(metric: str) -> dict[str, Any]:
        return _tools.get_incidents(ctx, metric)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_related_metrics"])
    def get_related_metrics(name: str) -> dict[str, Any]:
        return _tools.get_related_metrics(ctx, name)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["list_anomaly_events"])
    def list_anomaly_events(
        window: str = "7d",
        selector: str = "*",
        limit: int = 50,
        multi_metric: bool = False,
        include_unalerted: bool = False,
    ) -> dict[str, Any]:
        return _tools.list_anomaly_events(
            ctx, window, selector, limit, multi_metric, include_unalerted
        )

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_anomaly_event"])
    def get_anomaly_event(event_id: str, window: str = "7d") -> dict[str, Any]:
        return _tools.get_anomaly_event(ctx, event_id, window)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["list_alert_groups"])
    def list_alert_groups(
        window: str = "7d",
        status: str | None = None,
        family: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        return _tools.list_alert_groups(ctx, window, status, family, limit)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_alert_group"])
    def get_alert_group(group_id: str) -> dict[str, Any]:
        return _tools.get_alert_group(ctx, group_id)

    @mcp_server.tool(description=TOOL_DESCRIPTIONS["get_server_info"])
    def get_server_info() -> dict[str, Any]:
        return _tools.get_server_info(ctx)

    return mcp_server


def _register_unavailable(mcp_server: FastMCP, reason: str) -> None:
    """The data tools of a project-less server: same names, each answering *reason*.

    Registered under the real names (with their real descriptions) so an agent sees
    the whole surface and learns, on the first call, how to open a project.
    """
    message = (
        f"{reason} The guides still work: list_guides, get_guide, search_guides, "
        "validate_metric. To create a project run `dtk init <name>`; then start this "
        "server with `--project-dir <path>` (or set $DETECTKIT_PROJECT_DIR)."
    )

    def make(name: str) -> None:
        def unavailable() -> dict[str, Any]:
            raise McpProjectError(message)

        if name == "get_server_info":

            def info() -> dict[str, Any]:
                from detectkit import __version__  # noqa: PLC0415

                return {
                    "detectkit_version": __version__,
                    "project_name": None,
                    "project_open": False,
                    "reason": message,
                    "read_only": True,
                }

            mcp_server.tool(name=name, description=TOOL_DESCRIPTIONS[name])(info)
            return
        mcp_server.tool(name=name, description=TOOL_DESCRIPTIONS[name])(unavailable)

    for name in TOOL_DESCRIPTIONS:
        make(name)


def run_server(*, project_dir: str | None, selector: str, profile: str | None) -> None:
    """Resolve the project, build the server, and serve it over stdio until EOF/Ctrl-C.

    Echoes exactly one startup line to **stderr** (stdout is reserved for the
    MCP protocol itself once the server starts). Raises
    :class:`~detectkit.mcp.errors.McpError` on any resolution/build failure —
    the CLI command maps that to a clean exit.

    FINDING D: the ``mcp`` SDK is probed **first**, before any project/DB
    work — ``dtk mcp`` run without the ``[mcp]`` extra installed should fail
    instantly with the install hint, not after resolving the project and
    opening a database connection only to discard it.
    """
    _fastmcp_class()  # raises McpDependencyMissing early when the [mcp] extra is absent
    try:
        ctx = build_context(project_dir=project_dir, selector=selector, profile=profile)
    except McpError as exc:
        # RFC 0005: no project (or no reachable state) still serves the guides, so an
        # agent can help set the project up or fix profiles.yml.
        print(
            f"detectkit MCP server: no project open ({exc}); serving the guides only "
            "read_only=true",
            file=sys.stderr,
        )
        build_server(None, str(exc)).run()
        return
    server = build_server(ctx)
    default_profile = ctx.profiles_config.default_profile if ctx.profiles_config else None
    print(
        f"detectkit MCP server: project={ctx.project_config.name!r} "
        f"root={ctx.project_root} select={selector!r} "
        f"profile={(ctx.profile_name or default_profile)!r} "
        f"metrics={len(ctx.metric_names)} tables_ready={ctx.tables_ready} "
        "read_only=true",
        file=sys.stderr,
    )
    if ctx.probe_error is not None:
        print(f"  can't read the state database: {ctx.probe_error}", file=sys.stderr)
    server.run()

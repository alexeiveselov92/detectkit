"""The hosted MCP endpoint: the read tools over Streamable HTTP, per project.

The same 10 read tools stdio ``dtk mcp`` serves — same names, same descriptions
(:data:`~detectkit.mcp.descriptions.TOOL_DESCRIPTIONS`), same control-layer
queries — plus ``list_projects``, and each taking an optional ``project``
argument (required only when the server serves several). Every name starts with a
read verb (``list_`` / ``get_`` / ``query_`` / ``replay_``) and every tool is
annotated ``readOnlyHint``, so a gateway's tool selector can tell reads from the
writes phase 3 adds.

Built for a gateway in front:

- **Stateless** Streamable HTTP with JSON responses — no session affinity, so
  replicas behind a load balancer are interchangeable, and JSON-RPC ids (string
  or int) are echoed as sent.
- **Bounded.** Each call runs in a worker thread under ``tool_timeout``; one slow
  query returns an error instead of holding the gateway's whole route. (A stuck
  database call can't be killed mid-flight; it finishes in its thread and holds
  its project's lock until then.)
- **Identity.** The configured identity header (the gateway's claim-to-header
  email) is read per call and logged; phase 3 checks roles against it. A call
  without it is anonymous, which today means exactly what it will mean then:
  read-only.
"""

from __future__ import annotations

import functools
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from detectkit.control.errors import ControlError
from detectkit.control.registry import ProjectRegistry
from detectkit.mcp import tools as _tools
from detectkit.mcp.descriptions import TOOL_DESCRIPTIONS
from detectkit.mcp.errors import McpProjectError
from detectkit.serve.errors import ServeDependencyMissing
from detectkit.serve.settings import ServeSettings

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

try:  # FastMCP resolves the tools' ``ctx: Context`` annotation from this module's globals
    from mcp.server.fastmcp import Context
except ImportError:  # the extra is absent: fastmcp_class() raises the friendly error
    Context = Any  # type: ignore[misc,assignment]

_PROJECT_NOTE = (
    "\n\n        ``project`` names the detectkit project to read (see "
    "``list_projects``); it may be omitted when this server serves only one.\n        "
)

_LIST_PROJECTS = """List the detectkit projects this server serves.

        Each entry: the project ``name`` (pass it as ``project`` to every other
        tool), its in-scope metric count, whether its internal tables exist yet
        (``tables_ready`` — false before the project's first ``dtk run``), its
        state backend type and the access-scope selector. ``default_project`` is
        set when there is exactly one project, so ``project`` may be omitted.
        Call this first.
        """


def fastmcp_class() -> type[FastMCP]:
    """Import :class:`FastMCP` lazily, raising a friendly error when the SDK is absent."""
    try:
        from mcp.server.fastmcp import FastMCP  # noqa: PLC0415
    except ImportError as exc:
        raise ServeDependencyMissing(
            "dtk serve needs the serve extra — install it: pip install 'detectkit[serve]'"
        ) from exc
    return FastMCP


def _describe(name: str) -> str:
    return TOOL_DESCRIPTIONS[name].rstrip() + _PROJECT_NOTE


def build_hosted_mcp(
    registry: ProjectRegistry,
    settings: ServeSettings,
    *,
    log: Callable[[str], None] | None = None,
) -> FastMCP:
    """A stateless FastMCP server with ``list_projects`` + the 10 read tools."""
    import anyio  # noqa: PLC0415 - an SDK dependency, imported with it
    from mcp.server.transport_security import TransportSecuritySettings  # noqa: PLC0415
    from mcp.types import ToolAnnotations  # noqa: PLC0415

    emit = log or (lambda line: print(line, file=sys.stderr, flush=True))
    fastmcp_cls = fastmcp_class()
    server = fastmcp_cls(
        name="detectkit",
        instructions=(
            "Read access to detectkit monitoring projects: metric configs, loaded "
            "datapoints, detector results, replayed alert history, autotune runs "
            "and labeled incidents. Start with `list_projects`; pass its `name` "
            "as `project` to every other tool. Nothing here writes."
        ),
        stateless_http=True,
        json_response=True,
        log_level="WARNING",  # one `[serve]` line per call is the access log
        streamable_http_path="/mcp",
        # The gateway reaches the service under its own host name; the bearer
        # check (not a Host allowlist) is what guards this endpoint.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    header = settings.identity_header_key

    def identity(ctx: Context | None) -> str | None:
        if header is None or ctx is None:
            return None
        try:
            request = ctx.request_context.request
        except (AttributeError, ValueError, LookupError):
            return None
        headers = getattr(request, "headers", None)
        value = headers.get(header) if headers is not None else None
        return (value.strip() or None) if isinstance(value, str) else None

    async def call(
        tool: str,
        ctx: Context | None,
        project: str | None,
        fn: Callable[..., dict[str, Any]],
        *args: Any,
    ) -> dict[str, Any]:
        who = identity(ctx) or "anonymous"
        try:
            handle = registry.get(project)
        except ControlError as exc:
            raise McpProjectError(str(exc)) from exc
        emit(f"  [serve] {tool} project={handle.name} actor={who}")
        try:
            with anyio.fail_after(settings.tool_timeout):
                return await anyio.to_thread.run_sync(
                    functools.partial(fn, handle, *args), abandon_on_cancel=True
                )
        except TimeoutError as exc:
            raise McpProjectError(
                f"{tool} did not finish within {settings.tool_timeout:g}s; narrow the "
                "request (a smaller window or limit) and retry"
            ) from exc

    @server.tool(description=_LIST_PROJECTS, annotations=read_only)
    async def list_projects(ctx: Context) -> dict[str, Any]:
        emit(f"  [serve] list_projects actor={identity(ctx) or 'anonymous'}")
        return registry.list_projects()

    @server.tool(description=_describe("list_metrics"), annotations=read_only)
    async def list_metrics(
        ctx: Context, selector: str = "*", project: str | None = None
    ) -> dict[str, Any]:
        return await call("list_metrics", ctx, project, _tools.list_metrics, selector)

    @server.tool(description=_describe("get_metric"), annotations=read_only)
    async def get_metric(ctx: Context, name: str, project: str | None = None) -> dict[str, Any]:
        return await call("get_metric", ctx, project, _tools.get_metric, name)

    @server.tool(description=_describe("get_metric_status"), annotations=read_only)
    async def get_metric_status(
        ctx: Context, name: str, window: str = "7d", project: str | None = None
    ) -> dict[str, Any]:
        return await call("get_metric_status", ctx, project, _tools.get_metric_status, name, window)

    @server.tool(description=_describe("get_project_status"), annotations=read_only)
    async def get_project_status(
        ctx: Context,
        window: str = "7d",
        selector: str = "*",
        limit: int = 50,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await call(
            "get_project_status", ctx, project, _tools.get_project_status, window, selector, limit
        )

    @server.tool(description=_describe("query_datapoints"), annotations=read_only)
    async def query_datapoints(
        ctx: Context,
        metric: str,
        from_ts: str | None = None,
        to_ts: str | None = None,
        limit: int = 1000,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await call(
            "query_datapoints", ctx, project, _tools.query_datapoints, metric, from_ts, to_ts, limit
        )

    @server.tool(description=_describe("query_detections"), annotations=read_only)
    async def query_detections(
        ctx: Context,
        metric: str,
        detector_id: str | None = None,
        from_ts: str | None = None,
        to_ts: str | None = None,
        anomalies_only: bool = False,
        limit: int = 1000,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await call(
            "query_detections",
            ctx,
            project,
            _tools.query_detections,
            metric,
            detector_id,
            from_ts,
            to_ts,
            anomalies_only,
            limit,
        )

    @server.tool(description=_describe("replay_alerts"), annotations=read_only)
    async def replay_alerts(
        ctx: Context,
        metric: str,
        from_ts: str | None = None,
        to_ts: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await call(
            "replay_alerts", ctx, project, _tools.replay_alerts, metric, from_ts, to_ts
        )

    @server.tool(description=_describe("get_autotune_history"), annotations=read_only)
    async def get_autotune_history(
        ctx: Context,
        metric: str,
        limit: int = 5,
        include_decision_log: bool = False,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await call(
            "get_autotune_history",
            ctx,
            project,
            _tools.get_autotune_history,
            metric,
            limit,
            include_decision_log,
        )

    @server.tool(description=_describe("get_incidents"), annotations=read_only)
    async def get_incidents(
        ctx: Context, metric: str, project: str | None = None
    ) -> dict[str, Any]:
        return await call("get_incidents", ctx, project, _tools.get_incidents, metric)

    @server.tool(description=_describe("get_server_info"), annotations=read_only)
    async def get_server_info(ctx: Context, project: str | None = None) -> dict[str, Any]:
        return await call("get_server_info", ctx, project, _tools.get_server_info)

    return server

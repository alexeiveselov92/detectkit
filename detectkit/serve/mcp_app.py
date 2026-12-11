"""The hosted MCP endpoint: the read tools over Streamable HTTP, per project.

The same 15 read tools stdio ``dtk mcp`` serves — same names, same descriptions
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
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from detectkit.control.actor import Actor
from detectkit.control.errors import ControlError
from detectkit.control.registry import ProjectRegistry
from detectkit.mcp import tools as _tools
from detectkit.mcp.descriptions import KNOWLEDGE_DESCRIPTIONS, TOOL_DESCRIPTIONS
from detectkit.mcp.errors import McpProjectError
from detectkit.mcp.knowledge import register_knowledge
from detectkit.serve.errors import ServeDependencyMissing
from detectkit.serve.settings import ServeSettings

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from detectkit.serve.platform import Platform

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
    platform: Platform | None = None,
) -> FastMCP:
    """A stateless FastMCP server: ``list_projects`` + the 15 read tools, and —
    when *platform* is given (``--enable-writes``) — the phase-3a write tools."""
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
            "as `project` to every other tool. The detectkit guides (list_guides, "
            "get_guide, search_guides) and validate_metric need no project: read the "
            "matching guide before answering about configuration or commands."
            + (
                " Write tools (run_pipeline, run_autotune, unlock, clean) start jobs and "
                "need a role; unlock and clean take two steps (preview_* first). Poll "
                "get_job for a job's outcome; stop_job stops one. No tool sends an alert itself."
                + (
                    " Config changes are proposals: read get_metric_source, then "
                    "propose_metric_change with its digest."
                    if platform.config_store is not None
                    else ""
                )
                if platform is not None
                else " Nothing here writes."
            )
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
    register_knowledge(server, KNOWLEDGE_DESCRIPTIONS, annotations=read_only)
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

    async def act(
        tool: str, ctx: Context | None, thunk: Callable[[Actor], dict[str, Any]]
    ) -> dict[str, Any]:
        """A write-side call: the actor from the identity header, bounded like a read."""
        actor = Actor(identity=identity(ctx), via="mcp")
        try:
            with anyio.fail_after(settings.tool_timeout):
                result: dict[str, Any] = await anyio.to_thread.run_sync(
                    functools.partial(thunk, actor), abandon_on_cancel=True
                )
                return result
        except ControlError as exc:
            raise McpProjectError(str(exc)) from exc
        except TimeoutError as exc:
            raise McpProjectError(
                f"{tool} did not finish within {settings.tool_timeout:g}s"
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

    @server.tool(description=_describe("get_related_metrics"), annotations=read_only)
    async def get_related_metrics(
        ctx: Context, name: str, project: str | None = None
    ) -> dict[str, Any]:
        return await call("get_related_metrics", ctx, project, _tools.get_related_metrics, name)

    @server.tool(description=_describe("list_anomaly_events"), annotations=read_only)
    async def list_anomaly_events(
        ctx: Context,
        window: str = "7d",
        selector: str = "*",
        limit: int = 50,
        multi_metric: bool = False,
        include_unalerted: bool = False,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await call(
            "list_anomaly_events",
            ctx,
            project,
            _tools.list_anomaly_events,
            window,
            selector,
            limit,
            multi_metric,
            include_unalerted,
        )

    @server.tool(description=_describe("get_anomaly_event"), annotations=read_only)
    async def get_anomaly_event(
        ctx: Context, event_id: str, window: str = "7d", project: str | None = None
    ) -> dict[str, Any]:
        return await call(
            "get_anomaly_event", ctx, project, _tools.get_anomaly_event, event_id, window
        )

    @server.tool(description=_describe("list_alert_groups"), annotations=read_only)
    async def list_alert_groups(
        ctx: Context,
        window: str = "7d",
        status: str | None = None,
        family: str | None = None,
        limit: int = 50,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await call(
            "list_alert_groups",
            ctx,
            project,
            _tools.list_alert_groups,
            window,
            status,
            family,
            limit,
        )

    @server.tool(description=_describe("get_alert_group"), annotations=read_only)
    async def get_alert_group(
        ctx: Context, group_id: str, project: str | None = None
    ) -> dict[str, Any]:
        return await call("get_alert_group", ctx, project, _tools.get_alert_group, group_id)

    @server.tool(description=_describe("get_server_info"), annotations=read_only)
    async def get_server_info(ctx: Context, project: str | None = None) -> dict[str, Any]:
        return await call("get_server_info", ctx, project, _tools.get_server_info)

    if platform is not None:
        _register_write_tools(server, platform, act)

    return server


def _register_write_tools(
    server: FastMCP,
    platform: Platform,
    act: Callable[..., Awaitable[dict[str, Any]]],
) -> None:
    from mcp.types import ToolAnnotations  # noqa: PLC0415

    from detectkit.serve import write_tools as w  # noqa: PLC0415

    reads = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    starts = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
    previews = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)
    destroys = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

    @server.tool(description=WRITE_DESCRIPTIONS["run_pipeline"], annotations=starts)
    async def run_pipeline(
        ctx: Context,
        select: str,
        steps: list[str] | None = None,
        from_ts: str | None = None,
        to_ts: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await act(
            "run_pipeline",
            ctx,
            lambda a: w.run_pipeline(
                platform,
                a,
                project=project,
                select=select,
                steps=steps,
                from_ts=from_ts,
                to_ts=to_ts,
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["run_autotune"], annotations=starts)
    async def run_autotune(
        ctx: Context,
        metric: str,
        from_ts: str | None = None,
        to_ts: str | None = None,
        labels_yaml: str | None = None,
        scoring: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return await act(
            "run_autotune",
            ctx,
            lambda a: w.run_autotune(
                platform,
                a,
                project=project,
                metric=metric,
                from_ts=from_ts,
                to_ts=to_ts,
                labels_yaml=labels_yaml,
                scoring=scoring,
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["get_job"], annotations=reads)
    async def get_job(
        ctx: Context, job_id: str, tail: int = 50, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "get_job",
            ctx,
            lambda _a: w.get_job(platform, project=project, job_id=job_id, tail=tail),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["list_jobs"], annotations=reads)
    async def list_jobs(
        ctx: Context, limit: int = 20, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "list_jobs", ctx, lambda _a: w.list_jobs(platform, project=project, limit=limit)
        )

    @server.tool(description=WRITE_DESCRIPTIONS["stop_job"], annotations=destroys)
    async def stop_job(ctx: Context, job_id: str, project: str | None = None) -> dict[str, Any]:
        return await act(
            "stop_job", ctx, lambda a: w.stop_job(platform, a, project=project, job_id=job_id)
        )

    @server.tool(description=WRITE_DESCRIPTIONS["preview_unlock"], annotations=previews)
    async def preview_unlock(
        ctx: Context, select: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "preview_unlock",
            ctx,
            lambda a: w.preview_unlock(platform, a, project=project, select=select),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["unlock"], annotations=destroys)
    async def unlock(
        ctx: Context, select: str, confirmation: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "unlock",
            ctx,
            lambda a: w.unlock(
                platform, a, project=project, select=select, confirmation=confirmation
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["preview_clean"], annotations=previews)
    async def preview_clean(
        ctx: Context, metric: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "preview_clean",
            ctx,
            lambda a: w.preview_clean(platform, a, project=project, metric=metric),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["clean"], annotations=destroys)
    async def clean(
        ctx: Context, metric: str, confirmation: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "clean",
            ctx,
            lambda a: w.clean(
                platform, a, project=project, metric=metric, confirmation=confirmation
            ),
        )

    if platform.config_store is not None:
        _register_proposal_tools(server, platform, act)


def _register_proposal_tools(
    server: FastMCP,
    platform: Platform,
    act: Callable[..., Awaitable[dict[str, Any]]],
) -> None:
    from mcp.types import ToolAnnotations  # noqa: PLC0415

    from detectkit.serve import write_tools as w  # noqa: PLC0415

    reads = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    proposes = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
    previews = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)
    deletes = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)

    @server.tool(description=WRITE_DESCRIPTIONS["get_metric_source"], annotations=reads)
    async def get_metric_source(
        ctx: Context, metric: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "get_metric_source",
            ctx,
            lambda _a: w.get_metric_source(platform, project=project, metric=metric),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["list_proposals"], annotations=reads)
    async def list_proposals(
        ctx: Context, metric: str | None = None, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "list_proposals",
            ctx,
            lambda _a: w.list_proposals(platform, project=project, metric=metric),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["propose_metric_change"], annotations=proposes)
    async def propose_metric_change(
        ctx: Context, metric: str, yaml: str, base_digest: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "propose_metric_change",
            ctx,
            lambda a: w.propose_metric_change(
                platform, a, project=project, metric=metric, yaml=yaml, base_digest=base_digest
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["propose_metric_create"], annotations=proposes)
    async def propose_metric_create(
        ctx: Context, yaml: str, folder: str = "", project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "propose_metric_create",
            ctx,
            lambda a: w.propose_metric_create(
                platform, a, project=project, yaml=yaml, folder=folder
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["preview_delete_metric"], annotations=previews)
    async def preview_delete_metric(
        ctx: Context, metric: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "preview_delete_metric",
            ctx,
            lambda a: w.preview_delete_metric(platform, a, project=project, metric=metric),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["propose_metric_delete"], annotations=deletes)
    async def propose_metric_delete(
        ctx: Context, metric: str, confirmation: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "propose_metric_delete",
            ctx,
            lambda a: w.propose_metric_delete(
                platform, a, project=project, metric=metric, confirmation=confirmation
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["preview_suppress_alerts"], annotations=previews)
    async def preview_suppress_alerts(
        ctx: Context, metric: str, until: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "preview_suppress_alerts",
            ctx,
            lambda a: w.preview_suppress_alerts(
                platform, a, project=project, metric=metric, until=until
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["suppress_alerts"], annotations=proposes)
    async def suppress_alerts(
        ctx: Context, metric: str, until: str, confirmation: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "suppress_alerts",
            ctx,
            lambda a: w.suppress_alerts(
                platform, a, project=project, metric=metric, until=until, confirmation=confirmation
            ),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["propose_autotune_result"], annotations=proposes)
    async def propose_autotune_result(
        ctx: Context, job_id: str, project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "propose_autotune_result",
            ctx,
            lambda a: w.propose_autotune_result(platform, a, project=project, job_id=job_id),
        )

    @server.tool(description=WRITE_DESCRIPTIONS["save_incident_labels"], annotations=proposes)
    async def save_incident_labels(
        ctx: Context, metric: str, labels_yaml: str, name: str = "", project: str | None = None
    ) -> dict[str, Any]:
        return await act(
            "save_incident_labels",
            ctx,
            lambda a: w.save_incident_labels(
                platform, a, project=project, metric=metric, labels_yaml=labels_yaml, name=name
            ),
        )


WRITE_DESCRIPTIONS: dict[str, str] = {
    "run_pipeline": """Start `dtk run` for the metrics matching ``select``, as a background job.

        Returns a ``job_id`` at once; poll ``get_job`` until its ``status`` is no
        longer ``running``. ``steps`` defaults to ``["load", "detect"]``, which
        loads new data and recomputes detections but sends no alert — that needs
        the ``editor`` role. Including ``"alert"`` runs the real alert step, which
        may notify people, and needs the ``operator`` role. ``from_ts`` / ``to_ts``
        (``YYYY-MM-DD`` or ``YYYY-MM-DD HH:MM:SS``) bound the run like
        ``dtk run --from/--to``. One pipeline job per project runs at a time, and
        the spawned run takes the normal pipeline lock. Every call is audited.
        ``project`` as in the read tools.
        """,
    "run_autotune": """Start an advisory autotune for one metric, as a background job.

        Searches seasonality, detector type, threshold, window and the alert rule
        over the metric's already-loaded datapoints (the `dtk autotune` engine),
        scored against labeled incidents when there are any. Advisory: nothing is
        persisted and no config changes. Returns a ``job_id`` at once; poll
        ``get_job`` — when ``done``, its ``result`` holds the winner (detector,
        params, alert rule, score, decision log) and, with config writes on, its
        ``proposal`` the merged metric YAML, which ``propose_autotune_result``
        turns into a change. Labels: ``labels_yaml`` (the incident-labels format
        ``save_incident_labels`` takes) if given, else the metric's own (the
        newest ``incidents/<metric>/`` file), else unsupervised. ``from_ts`` /
        ``to_ts`` (``YYYY-MM-DD[ HH:MM:SS]``) bound the history; ``scoring``
        overrides the metric's scoring metric (``mcc``, ``f_beta``, ``event_f1``
        …). One advisory autotune per project runs at a time; it takes no
        pipeline lock and never blocks a run. Needs the ``editor`` role. Audited.
        ``project`` as in the read tools.
        """,
    "get_job": """Get one job's state: status, exit code and the last ``tail`` log lines.

        ``status`` is ``running``, ``done``, ``failed`` or ``stopped``. ``tail``
        defaults to 50 lines (cap 200). A job that reports a structured outcome
        (an advisory autotune) carries it as ``result``; a finished advisory
        autotune also carries ``proposal`` — the metric YAML with the winner merged
        in, against the current source of truth (or why it can't be built).
        Answers from any replica of the server. ``project`` as in the read tools.
        """,
    "list_jobs": """List the project's most recent jobs, newest first (no log lines).

        Each entry: ``job_id``, kind, label, who started it, status, exit code and
        timestamps. ``limit`` defaults to 20 (cap 100). ``project`` as in the read
        tools.
        """,
    "stop_job": """Stop a running job (terminate, then kill after a short grace period).

        The person who started the job may stop it as an editor; stopping someone
        else's job needs the operator role. A job runs on the server replica that
        started it, and only that replica can stop it: elsewhere the call is refused
        with a conflict. A load or detect step stopped midway resumes from its last
        saved point on the next run. ``project`` as in the read tools.
        """,
    "preview_unlock": """Step 1 of 2 for ``unlock``: show which pipeline locks it would clear.

        Changes nothing. Returns the metrics ``select`` matches, the ones whose
        pipeline lock is currently held (with when it was taken), and a
        ``confirmation`` token valid for a few minutes, for this exact selector
        and person only. Clearing a lock held by a run that is still alive lets a
        second run start on the same metric, so unlock only stuck locks. Needs the
        ``operator`` role. ``project`` as in the read tools.
        """,
    "unlock": """Step 2 of 2: clear the pipeline locks ``select`` matches (`dtk unlock`), as a job.

        Requires the ``confirmation`` token from ``preview_unlock`` for the same
        selector, issued to the same person. Returns a ``job_id``; poll
        ``get_job``. Needs the ``operator`` role. Audited. ``project`` as in the
        read tools.
        """,
    "preview_clean": """Step 1 of 2 for ``clean``: show what `dtk clean` would delete for one metric.

        Changes nothing. Lists the stored detector generations and alert states
        the metric's CURRENT config no longer produces (with row counts), any
        warnings (a config with no detectors would remove all of them), and a
        ``confirmation`` token valid for a few minutes, for this metric and person
        only. Needs the ``admin`` role. ``project`` as in the read tools.
        """,
    "clean": """Step 2 of 2: delete one metric's superseded rows (`dtk clean --execute`), as a job.

        Requires the ``confirmation`` token from ``preview_clean`` for the same
        metric, issued to the same person. The deletion can't be undone. Returns a
        ``job_id``; poll ``get_job``. Needs the ``admin`` role. Audited.
        ``project`` as in the read tools.
        """,
    "get_metric_source": """Get a metric's YAML file exactly as the source of truth holds it, plus its digest.

        In ``pr`` mode the source of truth is the repository's default branch (what
        production runs); in ``local`` mode, the project directory. Read this before
        proposing a change: ``propose_metric_change`` requires the returned
        ``digest`` as ``base_digest``, so a change can't overwrite a newer version.
        ``project`` as in the read tools.
        """,
    "list_proposals": """List the open pull requests detectkit opened for config changes.

        ``metric`` narrows to one metric's proposals. Each entry: number, title, URL,
        branch, creation time. In ``local`` mode changes are applied in place, so
        there are none. ``project`` as in the read tools.
        """,
    "propose_metric_change": """Propose a new version of a metric's YAML.

        Pass the WHOLE new file as ``yaml`` and the ``digest`` from
        ``get_metric_source`` as ``base_digest``. The YAML is validated first (the
        full metric config and every detector's parameters); an invalid config or a
        stale digest changes nothing. In ``pr`` mode this opens a pull request on the
        project repository — nothing is live until a person merges it, and runs keep
        using the default branch until then. In ``local`` mode the file is written in
        place (the previous version archived under ``metrics/.history/``). Changing a
        detector's parameters gives it a new ``detector_id``, so its detections
        recompute on the next run. Needs the ``editor`` role. Audited. ``project`` as
        in the read tools.
        """,
    "propose_metric_create": """Propose a new metric from its whole YAML.

        The file goes to ``metrics/[<folder>/]<name>.yml``. The YAML is validated
        first and its ``name`` must be unused in the project. In ``pr`` mode this
        opens a pull request (nothing is live until it is merged); in ``local`` mode
        the file is written. Needs the ``editor`` role. Audited. ``project`` as in the
        read tools.
        """,
    "preview_delete_metric": """Step 1 of 2 for deleting a metric: show what would happen.

        Changes nothing. Returns the file that would be removed, what removing it
        means in this mode, and a ``confirmation`` token valid for a few minutes, for
        this metric and person only. The metric's stored rows stay until
        ``dtk clean``. Needs the ``admin`` role. ``project`` as in the read tools.
        """,
    "propose_metric_delete": """Step 2 of 2: propose removing a metric's YAML file.

        Requires the ``confirmation`` token from ``preview_delete_metric`` for the
        same metric, issued to the same person. In ``pr`` mode this opens a pull
        request removing the file; in ``local`` mode the file is archived and
        removed. Needs the ``admin`` role. Audited. ``project`` as in the read tools.
        """,
    "preview_suppress_alerts": """Step 1 of 2 for silencing a metric's alerts until a time.

        Changes nothing. ``until`` is a UTC datetime (``2026-04-11 18:00:00``) or a
        date. Shows the YAML with ``suppress_until`` set on every alerting block of the
        metric (the rest of the file is kept as is where possible), what applying it
        means in this mode, and a ``confirmation`` token valid for a few minutes, for
        this metric, deadline and person only. While suppressed, the metric's alert
        step is skipped; loading and detection keep running. Needs the ``operator``
        role. ``project`` as in the read tools.
        """,
    "suppress_alerts": """Step 2 of 2: propose silencing a metric's alerts until ``until``.

        Requires the ``confirmation`` token from ``preview_suppress_alerts`` for the
        same metric and deadline, issued to the same person. In ``pr`` mode this opens
        a pull request — the suppression starts only once it is merged and deployed,
        so it is not an instant mute. In ``local`` mode the file is written and the
        next run honors it. Needs the ``operator`` role. Audited. ``project`` as in
        the read tools.
        """,
    "propose_autotune_result": """Turn a finished advisory autotune into a config change.

        Takes the ``job_id`` of a ``done`` ``run_autotune`` job. Merges the winner
        into the metric's CURRENT YAML in the source of truth: it replaces the
        detector the search tuned and keeps every other detector verbatim, and
        sets the alert rule on the first alerting block. Then it validates the
        result and submits it like ``propose_metric_change``: a pull request in
        ``pr`` mode (nothing is live until merged), an in-place write with an
        archive in ``local`` mode. The file is re-emitted, so hand-written
        comments are dropped (the diff shows everything). Review ``get_job``'s
        ``proposal`` first. Needs the ``editor`` role. Audited. ``project`` as in
        the read tools.
        """,
    "save_incident_labels": """Save ground-truth incidents for a metric, as a new labels file.

        ``labels_yaml`` uses the labels format ``dtk tune``'s Label mode writes: a
        mapping with ``metric`` (optional, must match), optional ``timezone``, and
        ``incidents`` — a list of ``{start, end}`` spans or single ``{at}`` points, each
        with an optional ``label``. It is validated, then written as a new versioned
        file ``incidents/<metric>/<metric>[-<name>]-<UTC stamp>.yml`` (labels are never
        overwritten; ``dtk autotune`` reads the newest). In ``pr`` mode that file
        arrives as a pull request. Anyone identified may label. Audited. ``project``
        as in the read tools.
        """,
}

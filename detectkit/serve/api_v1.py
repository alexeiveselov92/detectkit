"""``/api/v1`` — the platform's read-only JSON API (RFC 0001 phase 4a).

The HTTP twin of the hosted MCP read set, for the platform's web app (the later
phase-4 PRs) and for scripts. Every route is a ``GET`` over the same
control-layer query the matching MCP tool calls, so the two doors answer with the
same data, the same refusals and the same ISO-8601 / JSON-safe contract
(:mod:`detectkit.control.serialize`). The project is always named in the path —
the web is multi-project — and ``GET /api/v1/projects`` lists them.

::

    GET /api/v1/projects                                   list_projects
    GET /api/v1/projects/{p}                               get_server_info
    GET /api/v1/projects/{p}/status                        get_project_status
    GET /api/v1/projects/{p}/overview                      every status row, cached (4b·2)
    GET /api/v1/projects/{p}/metrics                       list_metrics
    GET /api/v1/projects/{p}/metrics/{m}                   get_metric
    GET /api/v1/projects/{p}/metrics/{m}/status            get_metric_status
    GET /api/v1/projects/{p}/metrics/{m}/datapoints        query_datapoints
    GET /api/v1/projects/{p}/metrics/{m}/detections        query_detections
    GET /api/v1/projects/{p}/metrics/{m}/alerts            replay_alerts
    GET /api/v1/projects/{p}/metrics/{m}/autotune-runs     get_autotune_history
    GET /api/v1/projects/{p}/metrics/{m}/incidents         get_incidents
    GET /api/v1/projects/{p}/metrics/{m}/related           get_related_metrics
    GET /api/v1/projects/{p}/events                        list_anomaly_events
    GET /api/v1/projects/{p}/events/{id}                   get_anomaly_event
    GET /api/v1/projects/{p}/alert-groups                  list_alert_groups
    GET /api/v1/projects/{p}/alert-groups/{id}             get_alert_group
    GET /api/v1/projects/{p}/metrics/{m}/source            the YAML text + digest
    GET /api/v1/projects/{p}/metrics/{m}/report            the HTML report
    GET /api/v1/projects/{p}/jobs                          list_jobs  (--enable-writes)
    GET /api/v1/projects/{p}/jobs/{id}                     get_job    (--enable-writes)

**Nothing here writes.** Mutations stay on the MCP write tools until a later
phase gives the web its own; any other method answers 405.

**The same front as ``/mcp``.** The ASGI gate in :mod:`detectkit.serve.app`
checks the bearer before a request reaches this handler; the identity header is
read per request and logged (``[serve] GET /api/v1/… actor=…``). Each request
runs its query in a worker thread under ``tool_timeout`` (504 when it runs out),
exactly like a tool call.

**Strict query strings.** An unknown parameter or a malformed number / boolean
is a 400 naming what the route accepts, so a typo can't silently fall back to a
default. Errors are ``{"error": "<message>"}`` with the control layer's own
status (400 / 403 / 404 / 409); an unexpected failure is a 500 and is logged.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, unquote

from detectkit.control import queries as q
from detectkit.control.errors import ControlError, InvalidRequestError, NotFoundError
from detectkit.control.project import ProjectHandle
from detectkit.control.registry import ProjectRegistry
from detectkit.serve.settings import ServeSettings

if TYPE_CHECKING:
    from detectkit.serve.app import Receive, Scope, Send
    from detectkit.serve.overview_cache import OverviewCache
    from detectkit.serve.platform import Platform

PREFIX = "/api/v1"

# A parameter: (query-string name, kind, default). Kinds: "str", "int", "bool".
_Param = tuple[str, str, Any]
_FROM_TO: tuple[_Param, ...] = (("from", "str", None), ("to", "str", None))
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


@dataclass(frozen=True)
class _Route:
    """One endpoint: its path pattern, its query parameters and what it runs.

    ``run(handle, path_args, params)`` returns a JSON-able dict, or a ``str`` for
    an ``html`` route. ``handle`` is ``None`` only for the project list.
    """

    pattern: tuple[str, ...]
    params: tuple[_Param, ...]
    run: Callable[..., Any]
    html: bool = False
    needs_platform: bool = False


_NO_PARAMS = _Route((), (), lambda _h, _a, _p: None)


def _metric_routes() -> list[_Route]:
    base = ("projects", "{project}", "metrics", "{metric}")
    return [
        _Route(base, (), lambda h, a, p: q.get_metric(h, a["metric"])),
        _Route(
            (*base, "status"),
            (("window", "str", "7d"),),
            lambda h, a, p: q.get_metric_status(h, a["metric"], p["window"]),
        ),
        _Route(
            (*base, "datapoints"),
            (*_FROM_TO, ("limit", "int", 1000)),
            lambda h, a, p: q.query_datapoints(h, a["metric"], p["from"], p["to"], p["limit"]),
        ),
        _Route(
            (*base, "detections"),
            (
                ("detector_id", "str", None),
                *_FROM_TO,
                ("anomalies_only", "bool", False),
                ("limit", "int", 1000),
            ),
            lambda h, a, p: q.query_detections(
                h,
                a["metric"],
                p["detector_id"],
                p["from"],
                p["to"],
                p["anomalies_only"],
                p["limit"],
            ),
        ),
        _Route(
            (*base, "alerts"),
            _FROM_TO,
            lambda h, a, p: q.replay_alerts(h, a["metric"], p["from"], p["to"]),
        ),
        _Route(
            (*base, "autotune-runs"),
            (("limit", "int", 5), ("include_decision_log", "bool", False)),
            lambda h, a, p: q.get_autotune_history(
                h, a["metric"], p["limit"], p["include_decision_log"]
            ),
        ),
        _Route((*base, "incidents"), (), lambda h, a, p: q.get_incidents(h, a["metric"])),
        _Route((*base, "related"), (), lambda h, a, p: q.get_related_metrics(h, a["metric"])),
        _Route((*base, "source"), (), lambda h, a, p: q.metric_source(h, a["metric"])),
        _Route(
            (*base, "report"),
            (("window", "str", "7d"),),
            lambda h, a, p: q.metric_report_html(h, a["metric"], p["window"]),
            html=True,
        ),
    ]


def build_routes(platform: Platform | None, overview: OverviewCache | None = None) -> list[_Route]:
    """Every ``/api/v1`` route; the job routes run against *platform* when present,
    the ``overview`` route against the overview cache (``--overview-refresh``)."""
    proj = ("projects", "{project}")

    def overview_rows(h: ProjectHandle, _a: dict[str, str], p: dict[str, Any]) -> dict[str, Any]:
        if overview is None:
            raise NotFoundError(
                "the overview cache is off: start the server with --overview-refresh, or "
                "read each row from …/metrics/{metric}/status"
            )
        return overview.project(h.name).snapshot(p["window"], p["since"])

    def list_jobs(h: ProjectHandle, _a: dict[str, str], p: dict[str, Any]) -> dict[str, Any]:
        from detectkit.serve import write_tools as w  # noqa: PLC0415

        assert platform is not None
        return w.list_jobs(platform, project=h.name, limit=p["limit"])

    def get_job(h: ProjectHandle, a: dict[str, str], p: dict[str, Any]) -> dict[str, Any]:
        from detectkit.serve import write_tools as w  # noqa: PLC0415

        assert platform is not None
        return w.get_job(platform, project=h.name, job_id=a["job"], tail=p["tail"])

    return [
        _Route(proj, (), lambda h, a, p: q.get_server_info(h)),
        _Route(
            (*proj, "status"),
            (("window", "str", "7d"), ("selector", "str", "*"), ("limit", "int", 50)),
            lambda h, a, p: q.get_project_status(h, p["window"], p["selector"], p["limit"]),
        ),
        _Route(
            (*proj, "overview"), (("window", "str", "7d"), ("since", "int", None)), overview_rows
        ),
        _Route(
            (*proj, "metrics"),
            (("selector", "str", "*"),),
            lambda h, a, p: q.list_metrics(h, p["selector"]),
        ),
        _Route(
            (*proj, "events"),
            (
                ("window", "str", "7d"),
                ("selector", "str", "*"),
                ("limit", "int", 50),
                ("multi_metric", "bool", False),
                ("include_unalerted", "bool", False),
            ),
            lambda h, a, p: q.list_anomaly_events(
                h,
                p["window"],
                p["selector"],
                p["limit"],
                p["multi_metric"],
                p["include_unalerted"],
            ),
        ),
        _Route(
            (*proj, "events", "{event}"),
            (("window", "str", "7d"),),
            lambda h, a, p: q.get_anomaly_event(h, a["event"], p["window"]),
        ),
        _Route(
            (*proj, "alert-groups"),
            (
                ("window", "str", "7d"),
                ("status", "str", None),
                ("family", "str", None),
                ("limit", "int", 50),
            ),
            lambda h, a, p: q.list_alert_groups(
                h, p["window"], p["status"], p["family"], p["limit"]
            ),
        ),
        _Route(
            (*proj, "alert-groups", "{group}"),
            (),
            lambda h, a, p: q.get_alert_group(h, a["group"]),
        ),
        *_metric_routes(),
        _Route((*proj, "jobs"), (("limit", "int", 20),), list_jobs, needs_platform=True),
        _Route((*proj, "jobs", "{job}"), (("tail", "int", 50),), get_job, needs_platform=True),
    ]


def _match(routes: list[_Route], segments: list[str]) -> tuple[_Route, dict[str, str]] | None:
    for route in routes:
        if len(route.pattern) != len(segments):
            continue
        args: dict[str, str] = {}
        for want, got in zip(route.pattern, segments, strict=True):
            if want.startswith("{"):
                if not got:
                    break
                args[want[1:-1]] = got
            elif want != got:
                break
        else:
            return route, args
    return None


def _parse_params(route: _Route, raw_query: bytes) -> dict[str, Any]:
    allowed = {name: (kind, default) for name, kind, default in route.params}
    values: dict[str, Any] = {name: default for name, (_k, default) in allowed.items()}
    pairs = parse_qsl(raw_query.decode("latin-1"), keep_blank_values=True)
    for name, value in pairs:
        if name not in allowed:
            accepted = ", ".join(sorted(allowed)) or "none"
            raise InvalidRequestError(
                f"unknown query parameter {name!r} (this route accepts: {accepted})"
            )
        kind, _default = allowed[name]
        if kind == "int":
            try:
                values[name] = int(value)
            except ValueError:
                raise InvalidRequestError(f"{name} must be an integer, not {value!r}") from None
        elif kind == "bool":
            low = value.strip().lower()
            if low not in _TRUE | _FALSE:
                raise InvalidRequestError(f"{name} must be true or false, not {value!r}")
            values[name] = low in _TRUE
        else:
            values[name] = value
    return values


def _json_default(o: Any) -> Any:
    """Numpy scalars/arrays that slip past the serialize contract still encode."""
    import numpy as np  # noqa: PLC0415

    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


async def _reply(send: Send, status: int, body: bytes, content_type: str, **extra: str) -> None:
    headers = [
        (b"content-type", content_type.encode()),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
    ]
    headers += [(k.encode(), v.encode()) for k, v in extra.items()]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _reply_json(send: Send, status: int, payload: Any, **extra: str) -> None:
    body = json.dumps(payload).encode("utf-8")
    await _reply(send, status, body, "application/json", **extra)


class ApiV1:
    """The ``/api/v1`` ASGI handler (mounted behind the bearer gate)."""

    def __init__(
        self,
        registry: ProjectRegistry,
        settings: ServeSettings,
        *,
        platform: Platform | None = None,
        overview: OverviewCache | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._registry = registry
        self._settings = settings
        self._platform = platform
        self._routes = build_routes(platform, overview)
        self._log = log or (lambda _line: None)

    def _identity(self, scope: Scope) -> str | None:
        key = self._settings.identity_header_key
        if key is None:
            return None
        raw = dict(scope.get("headers") or []).get(key.encode("latin-1"))
        if not raw:
            return None
        return raw.decode("latin-1").strip() or None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        import anyio  # noqa: PLC0415 - a dependency of the serve extra

        path: str = scope.get("path") or ""
        who = self._identity(scope) or "anonymous"
        if scope.get("method") != "GET":
            await _reply_json(
                send,
                405,
                {"error": f"{scope.get('method')} not allowed: /api/v1 is read-only"},
                allow="GET",
            )
            return
        # Split the *raw* path, then decode each segment: ASGI's ``path`` is already
        # percent-decoded, so a name holding an encoded "/" would split wrongly.
        raw = scope.get("raw_path") or path.encode("utf-8")
        rest = raw.decode("latin-1").split("?", 1)[0][len(PREFIX) :].strip("/")
        segments = [unquote(s) for s in rest.split("/")] if rest else []
        self._log(f"  [serve] GET {path} actor={who}")
        try:
            if segments == ["projects"]:
                _parse_params(_NO_PARAMS, scope.get("query_string") or b"")
                await _reply_json(send, 200, self._registry.list_projects())
                return
            matched = _match(self._routes, segments)
            if matched is None:
                raise NotFoundError(f"no such endpoint: {path}")
            route, args = matched
            params = _parse_params(route, scope.get("query_string") or b"")
            handle = self._registry.get(args["project"])
            if route.needs_platform and self._platform is None:
                raise NotFoundError("jobs exist only when the server runs with --enable-writes")
            with anyio.fail_after(self._settings.tool_timeout):
                result = await anyio.to_thread.run_sync(
                    functools.partial(route.run, handle, args, params), abandon_on_cancel=True
                )
            if route.html:
                body = str(result).encode("utf-8")
                content_type = "text/html; charset=utf-8"
            else:
                # allow_nan=False: a NaN must fail loudly here, not reach a client as `NaN`.
                body = json.dumps(result, default=_json_default, allow_nan=False).encode()
                content_type = "application/json"
        except ControlError as exc:
            await _reply_json(send, exc.http_status, {"error": str(exc)})
            return
        except TimeoutError:
            await _reply_json(
                send,
                504,
                {
                    "error": f"the request did not finish within "
                    f"{self._settings.tool_timeout:g}s; narrow it (a smaller window or "
                    "limit) and retry"
                },
            )
            return
        except Exception as exc:  # noqa: BLE001 - an API must answer, not drop the connection
            self._log(f"  [serve] 500 {path}: {type(exc).__name__}: {exc}")
            await _reply_json(send, 500, {"error": f"internal error: {type(exc).__name__}"})
            return
        await _reply(send, 200, body, content_type)

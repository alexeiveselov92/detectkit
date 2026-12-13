"""Local browser server for ``dtk ui`` — the project-level monitoring cockpit.

A pure-stdlib localhost server, mirroring ``detectkit/tuning/server.py``'s
shape: bound to ``127.0.0.1`` with a one-shot token, serving the cockpit shell
plus a small JSON/HTML API. Unlike the tune server it never self-shuts-down —
it runs until Ctrl-C — and the token is checked on **every** route (GET and
POST), since this page stays open and polls in the background rather than
ending after one write.

This module is a *door*: each handler parses the request, calls the control
layer (:mod:`detectkit.control.queries` / :mod:`detectkit.control.actions`)
on the session's :class:`~detectkit.control.project.ProjectHandle` with a local
:class:`~detectkit.control.actor.Actor`, and renders the answer. A
:class:`~detectkit.control.errors.ControlError` maps to its HTTP status; any
other exception is a 400 that keeps the server serving.

The server never runs the pipeline in-process and takes no pipeline lock: the
run/autotune/unlock/clean/tune actions spawn the real ``dtk`` CLI as a
subprocess, exactly as if typed at a terminal. The handle's lock (``db_lock``)
serializes every DB-touching route — the manager holds one connection — and is
never held while a subprocess runs.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
import threading
import webbrowser
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import parse_qs, quote, unquote, urlparse

from detectkit import __version__
from detectkit.control import actions, drafts, queries
from detectkit.control.actions import DEFAULT_TUNE_URL_TIMEOUT
from detectkit.control.actor import Actor
from detectkit.control.drafts import build_form_meta  # noqa: F401 - re-exported for dtk ui
from detectkit.control.errors import ControlError
from detectkit.control.jobs import JobManager
from detectkit.control.overview import ALL_WINDOW_PRESETS
from detectkit.control.project import ProjectHandle
from detectkit.ui.html import icon_bytes, manifest_json, render_ui_html
from detectkit.utils.datetime_utils import now_utc_naive

if TYPE_CHECKING:
    from detectkit.config.metric_config import MetricConfig
    from detectkit.config.profile import ProfilesConfig
    from detectkit.config.project_config import ProjectConfig
    from detectkit.database.internal_tables import InternalTablesManager

_MAX_BODY = 1_000_000
_DEFAULT_TUNE_URL_TIMEOUT = DEFAULT_TUNE_URL_TIMEOUT
_ACTOR = Actor.local("web")


@contextlib.contextmanager
def _quiet_stderr() -> Iterator[None]:
    """Silence OS-level stderr for the duration of the block (see tuning/server.py)."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        yield
        return
    saved = os.dup(2)
    try:
        os.dup2(devnull, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(devnull)


class _UiServer(ThreadingHTTPServer):
    """Localhost server holding the session's project handle and job registry."""

    # Don't block interpreter exit on in-flight request threads.
    daemon_threads = True

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(address, handler)
        self.token: str = ""
        self.html: str = ""
        self.project: ProjectHandle | None = None
        self.initial_window: str = "30d"
        self.form_meta: dict[str, Any] = {"channels": [], "profiles": [], "default_profile": None}
        self.echo: Callable[[str], None] = print
        self.tune_url_timeout: float = _DEFAULT_TUNE_URL_TIMEOUT
        # a finished job may have written state: shared reads re-check their stamps
        self.jobs = JobManager(on_exit=lambda _job: self._state_moved())

    def _state_moved(self) -> None:
        if self.project is not None:
            self.project.memo.forget_activity()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Keep the terminal clean: a client dropping its socket is routine.

        The stdlib default dumps a full traceback for every handler-thread
        exception — on Ctrl-C (or a browser aborting a slow request) that
        floods the terminal with BrokenPipe walls. Client disconnects are
        swallowed; anything else is echoed as one compact line.
        """
        exc = sys.exc_info()[1]
        if isinstance(exc, BrokenPipeError | ConnectionResetError | ConnectionAbortedError):
            return
        self.echo(f"  [ui] request error: {type(exc).__name__}: {exc}")

    @property
    def session(self) -> ProjectHandle:
        assert self.project is not None, "build the server with build_ui_server()"
        return self.project

    # Read-only views kept for callers that predate the project handle.
    @property
    def project_root(self) -> Path:
        return self.session.project_root

    @property
    def metrics(self) -> list[tuple[Path, MetricConfig]]:
        return self.session.metrics

    @property
    def db_lock(self) -> threading.Lock:
        return self.session.lock


# The install icons carry nothing about the project; a phone's home screen fetches
# them without the page's token. Everything else, the manifest included (its start
# URL holds the token), stays behind it.
_PUBLIC_PATHS = frozenset({"/icon-192.png", "/icon-512.png"})


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:  # silence default stderr logging
        return

    def _srv(self) -> _UiServer:
        return cast(_UiServer, self.server)

    def _authorized(self, srv: _UiServer) -> bool:
        parsed = urlparse(self.path)
        if parsed.path in _PUBLIC_PATHS:
            return True
        query = parse_qs(parsed.query)
        return query.get("token", [""])[0] == srv.token

    def do_GET(self) -> None:
        srv = self._srv()
        if not self._authorized(srv):
            self._reply_error(403, "bad token")
            return
        try:
            self._route_get(srv)
        except ControlError as exc:
            self._reply_error(exc.http_status, str(exc))
        except Exception as exc:  # noqa: BLE001 — never crash the server on bad input
            self._reply_error(400, str(exc))

    def do_POST(self) -> None:
        srv = self._srv()
        if not self._authorized(srv):
            self._reply_error(403, "bad token")
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > _MAX_BODY:
            self._reply_error(413, "request body too large")
            return
        body = self.rfile.read(length) if length > 0 else b""
        try:
            self._route_post(srv, body)
        except ControlError as exc:
            self._reply_error(exc.http_status, str(exc))
        except Exception as exc:  # noqa: BLE001 — 400 and keep serving
            self._reply_error(400, str(exc))

    # ── routing ──────────────────────────────────────────────────────────

    def _route_get(self, srv: _UiServer) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        project = srv.session
        window = query.get("window", [srv.initial_window])[0]

        if path == "/":
            self._reply_html(srv.html)
        elif path == "/api/activity":
            self._reply_json(queries.metric_activity(project))
        elif path == "/api/overview":
            self._reply_json(queries.overview(project, window))
        elif path.startswith("/api/stats/"):
            name = unquote(path[len("/api/stats/") :])
            self._reply_json(queries.metric_stats(project, name, window))
        elif path.startswith("/metric/"):
            name = unquote(path[len("/metric/") :])
            self._reply_html(queries.metric_report_html(project, name, window))
        elif path.startswith("/api/report/"):
            # The metric page's chart (RFC 0004): the report's data, mounted in the page.
            name = unquote(path[len("/api/report/") :])
            with_events = query.get("events", ["1"])[0] not in ("0", "false")
            self._reply_json(queries.metric_report_payload(project, name, window, with_events))
        elif path.startswith("/api/report-events/"):
            name = unquote(path[len("/api/report-events/") :])
            self._reply_json(queries.metric_report_events_payload(project, name, window))
        elif path.startswith("/api/history/"):
            name = unquote(path[len("/api/history/") :])
            self._reply_json(queries.metric_history(project, name))
        elif path.startswith("/api/history-file/"):
            name = unquote(path[len("/api/history-file/") :])
            file = query.get("file", [""])[0]
            self._reply_json(queries.metric_history_file(project, name, file))
        elif path.startswith("/api/tune-payload/"):
            # The Tune tab mounts the cockpit in the page; its buttons post back here.
            from detectkit.control import tune  # noqa: PLC0415

            name = unquote(path[len("/api/tune-payload/") :])
            base = f"/api/tune/{quote(name, safe='')}"
            token = f"?token={quote(srv.token, safe='')}"
            payload = tune.tune_payload(
                project,
                name,
                save_url=f"{base}/apply{token}",
                labels_save_url=f"{base}/labels{token}",
                autotune_url=f"{base}/autotune{token}",
            )
            self._reply_json(payload)
        elif path == "/manifest.webmanifest":
            self._reply_bytes(
                manifest_json(project.project_config.name, srv.token).encode("utf-8"),
                "application/manifest+json",
            )
        elif path in ("/icon-192.png", "/icon-512.png"):
            self._reply_bytes(icon_bytes(path[1:]), "image/png")
        elif path == "/api/jobs":
            self._reply_json({"jobs": srv.jobs.list_snapshots()})
        elif path.startswith("/api/job/"):
            job_id = path[len("/api/job/") :]
            offset = _parse_int(query.get("offset", ["0"])[0], default=0)
            self._reply_json(actions.job_status(srv.jobs, job_id, offset))
        elif path == "/api/metrics":
            self._reply_json({"metrics": queries.metric_entries(project)})
        elif path.startswith("/api/metric-source/"):
            name = unquote(path[len("/api/metric-source/") :])
            self._reply_json(queries.metric_source(project, name))
        elif path.startswith("/api/clean-preview/"):
            name = unquote(path[len("/api/clean-preview/") :])
            self._reply_json(queries.clean_preview(project, srv.jobs, name))
        elif path == "/api/events":
            # Anomaly events across metrics (RFC 0002) — the same ISO contract as
            # the MCP tool and dtk serve's /api/v1/…/events, so one renderer reads both.
            self._reply_json(
                queries.list_anomaly_events(
                    project,
                    window,
                    "*",
                    _parse_int(query.get("limit", ["200"])[0], default=200),
                    query.get("multi_metric", ["false"])[0] == "true",
                    query.get("include_unalerted", ["false"])[0] == "true",
                )
            )
        elif path.startswith("/api/event/") and path.endswith("/deviation"):
            event_id = unquote(path[len("/api/event/") : -len("/deviation")])
            self._reply_json(queries.event_deviation(project, event_id, window))
        elif path.startswith("/api/event/"):
            event_id = unquote(path[len("/api/event/") :])
            self._reply_json(queries.get_anomaly_event(project, event_id, window))
        elif path == "/api/relations":
            # The project's metric map (the Families view); the 30-day lint only on ask.
            from detectkit.control.relations_map import get_metric_relations  # noqa: PLC0415

            derived = query.get("derived", ["false"])[0] == "true"
            self._reply_json(get_metric_relations(project, derived))
        elif path.startswith("/api/related/"):
            name = unquote(path[len("/api/related/") :])
            self._reply_json(queries.get_related_metrics(project, name))
        elif path == "/api/alert-groups":
            status = query.get("status", [None])[0] or None
            self._reply_json(queries.list_alert_groups(project, window, status, None, 200))
        elif path.startswith("/api/alert-group/"):
            group_id = unquote(path[len("/api/alert-group/") :])
            self._reply_json(queries.get_alert_group(project, group_id))
        else:
            self._reply_error(404, "not found")

    def _route_post(self, srv: _UiServer, body: bytes) -> None:
        path = urlparse(self.path).path
        project, jobs = srv.session, srv.jobs
        if path == "/api/run":
            p = _load_json(body)
            self._reply_json(
                actions.start_run(
                    project,
                    jobs,
                    _ACTOR,
                    select=p.get("select"),
                    steps=p.get("steps"),
                    from_date=p.get("from"),
                    to_date=p.get("to"),
                    full_refresh=p.get("full_refresh", False),
                    force=p.get("force", False),
                )
            )
        elif path == "/api/autotune":
            p = _load_json(body)
            self._reply_json(
                actions.start_autotune(
                    project,
                    jobs,
                    _ACTOR,
                    select=p.get("select"),
                    from_date=p.get("from"),
                    to_date=p.get("to"),
                )
            )
        elif path == "/api/unlock":
            p = _load_json(body)
            self._reply_json(actions.start_unlock(project, jobs, _ACTOR, select=p.get("select")))
        elif path == "/api/clean":
            p = _load_json(body)
            self._reply_json(actions.start_clean(project, jobs, _ACTOR, metric=p.get("metric")))
        elif path == "/api/tune":
            p = _load_json(body)
            self._reply_json(
                actions.start_tune(
                    project, jobs, _ACTOR, metric=p.get("metric"), url_timeout=srv.tune_url_timeout
                )
            )
        elif path.startswith("/api/tune/") and path.count("/") == 4:
            # The Tune tab's three buttons: /api/tune/<metric>/{apply,labels,autotune}.
            from detectkit.control import tune  # noqa: PLC0415

            rest = path[len("/api/tune/") :]
            name, _, action = rest.rpartition("/")
            name = unquote(name)
            if action == "apply":
                result = tune.apply_tuned(project, _ACTOR, name, body)
                srv.echo(f"  [ui] tuned metric '{name}' (archived at {result['archived']})")
                self._reply_json({**result, "metrics": queries.metric_entries(project)})
            elif action == "labels":
                result = tune.save_labels(project, _ACTOR, name, body)
                srv.echo(f"  [ui] saved incident labels for '{name}' ({result['saved']})")
                self._reply_json(result)
            elif action == "autotune":
                self._reply_json(tune.run_autotune(project, name, body, srv.echo))
            else:
                self._reply_error(404, "not found")
        elif path.startswith("/api/job/") and path.endswith("/stop"):
            job_id = path[len("/api/job/") : -len("/stop")].rstrip("/")
            self._reply_json(actions.stop_job(project, jobs, _ACTOR, job_id))
        elif path == "/api/metric-parse":
            # Pure CPU (parse + validate): no lock, no file or DB access.
            self._reply_json(drafts.parse_metric_draft(_load_json(body).get("text")))
        elif path == "/api/osi-inspect":
            self._reply_json(drafts.osi_inspect(_load_json(body).get("text")))
        elif path == "/api/osi-import":
            self._reply_json(drafts.osi_import(_load_json(body)))
        elif path == "/api/metric-create":
            self._handle_metric_create(srv, body)
        elif path.startswith("/api/metric/") and path.endswith("/update"):
            name = unquote(path[len("/api/metric/") : -len("/update")].rstrip("/"))
            self._handle_metric_update(srv, name, body)
        elif path.startswith("/api/metric/") and path.endswith("/delete"):
            name = unquote(path[len("/api/metric/") : -len("/delete")].rstrip("/"))
            self._handle_metric_delete(srv, name, body)
        else:
            self._reply_error(404, "not found")

    # ── metric file CRUD (see detectkit/control/actions.py) ──────────────
    #
    # Each reply carries the refreshed metric list, so the page re-syncs its
    # session list in the same round trip.

    def _handle_metric_create(self, srv: _UiServer, body: bytes) -> None:
        p = _load_json(body)
        result = actions.create_metric(
            srv.session, _ACTOR, text=p.get("text"), folder=p.get("folder")
        )
        srv.echo(f"  [ui] created metric '{result['name']}' ({result['file']})")
        self._reply_json({**result, "metrics": queries.metric_entries(srv.session)})

    def _handle_metric_update(self, srv: _UiServer, name: str, body: bytes) -> None:
        p = _load_json(body)
        result = actions.update_metric(
            srv.session, srv.jobs, _ACTOR, name, text=p.get("text"), digest=p.get("digest")
        )
        file = result.pop("file")
        srv.echo(f"  [ui] updated metric '{name}' ({file})")
        self._reply_json({**result, "metrics": queries.metric_entries(srv.session)})

    def _handle_metric_delete(self, srv: _UiServer, name: str, body: bytes) -> None:
        p = _load_json(body)
        result = actions.delete_metric(
            srv.session, srv.jobs, _ACTOR, name, confirm=p.get("confirm")
        )
        srv.echo(f"  [ui] deleted metric '{name}' (archived at {result['archived']})")
        self._reply_json({**result, "metrics": queries.metric_entries(srv.session)})

    # ── response helpers ─────────────────────────────────────────────────

    def _reply_html(self, html: str) -> None:
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reply_bytes(self, body: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reply_json(self, payload: dict[str, Any]) -> None:
        # allow_nan=False: a NaN leaking into a stat must fail loudly here (a
        # 400 with the message) — the default emits bare `NaN`, which is not
        # JSON and would die opaquely in the browser's JSON.parse instead.
        resp = json.dumps(payload, default=_json_default, allow_nan=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def _reply_error(self, code: int, detail: str) -> None:
        """Error response with the detail in the UTF-8 body, not the status line.

        Mirrors ``tuning/server.py``: the status line is latin-1 only, and an
        exception message can carry non-ASCII (e.g. an ``≈`` from a validation
        error), so the detail rides in the body instead. Errors other than the
        routine bad-token 403 are also echoed to the terminal — a page stuck on
        a failing request should be diagnosable without opening devtools.
        ``/api/metric-parse`` 400s are exempt too: that route powers the
        editor's *live draft validation*, so "invalid config" is its routine,
        per-keystroke outcome (surfaced in the page's validation chip), not an
        operational error worth a terminal line.
        """
        path = urlparse(self.path).path
        routine = code == 403 or (code == 400 and path == "/api/metric-parse")
        if code >= 400 and not routine:
            first_line = detail.splitlines()[0] if detail else ""
            self._srv().echo(f"  [ui] {code} {path}: {first_line}")
        body = detail.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _parse_int(value: str, *, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _load_json(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    parsed = json.loads(body.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("request body must be a JSON object")
    return parsed


def _json_default(o: Any) -> Any:
    """JSON fallback for numpy scalars/arrays that might leak into a payload."""
    import numpy as np

    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


_EMPTY_FORM_META: dict[str, Any] = {"channels": [], "profiles": [], "default_profile": None}


def _boot_payload(
    project: ProjectHandle, initial_window: str, form_meta: dict[str, Any]
) -> dict[str, Any]:
    """The ``GET /`` shell payload: project + metric list, no stats, no URLs."""
    return {
        "project": project.name,
        "initial_window": initial_window,
        "version": __version__,
        "metrics": queries.metric_entries(project),
        "generated_at": int(now_utc_naive().timestamp() * 1000),
        "form_meta": form_meta,
    }


def build_ui_server(
    *,
    project_config: ProjectConfig,
    project_root: Path,
    metrics: list[tuple[Path, MetricConfig]],
    internal_manager: InternalTablesManager,
    initial_window: str,
    profile: str | None = None,
    echo: Callable[[str], None] = print,
    tune_url_timeout: float = _DEFAULT_TUNE_URL_TIMEOUT,
    form_meta: dict[str, Any] | None = None,
    profiles_config: ProfilesConfig | None = None,
) -> tuple[_UiServer, str]:
    """Construct (without running) the UI server; return ``(server, page_url)``.

    The session's project handle wraps the read-write manager the ``dtk ui``
    command already opened (it ran ``ensure_tables()``, so the tables are
    ready). No URLs are baked into the boot payload — the client reads
    ``token`` from ``location.search`` and builds every API URL itself, so the
    same served HTML works regardless of which port was bound. ``form_meta``
    (see :func:`build_form_meta`) defaults to an empty shape when omitted.
    """
    if initial_window not in ALL_WINDOW_PRESETS:
        allowed = ", ".join(sorted(ALL_WINDOW_PRESETS))
        raise ValueError(f"Unknown window preset {initial_window!r}. Choose one of: {allowed}.")

    project = ProjectHandle(
        project_root=project_root,
        project_config=project_config,
        profiles_config=profiles_config,
        internal=internal_manager,
        profile_name=profile,
        selector="*",
        metrics_by_name={config.name: (path, config) for path, config in metrics},
        tables_ready=True,
    )
    resolved_form_meta = form_meta if form_meta is not None else _EMPTY_FORM_META
    server = _UiServer(("127.0.0.1", 0), _Handler)
    token = secrets.token_urlsafe(16)
    port = int(server.server_address[1])
    server.token = token
    server.project = project
    server.initial_window = initial_window
    server.form_meta = resolved_form_meta
    server.echo = echo
    server.tune_url_timeout = tune_url_timeout
    server.html = render_ui_html(
        _boot_payload(project, initial_window, resolved_form_meta),
        manifest_href=f"manifest.webmanifest?token={token}",
    )
    return server, f"http://127.0.0.1:{port}/?token={token}"


def serve_ui(
    *,
    project_config: ProjectConfig,
    project_root: Path,
    metrics: list[tuple[Path, MetricConfig]],
    internal_manager: InternalTablesManager,
    initial_window: str,
    profile: str | None = None,
    echo: Callable[[str], None] = print,
    open_browser: bool = True,
    tune_url_timeout: float = _DEFAULT_TUNE_URL_TIMEOUT,
    form_meta: dict[str, Any] | None = None,
    profiles_config: ProfilesConfig | None = None,
) -> None:
    """Serve the cockpit until Ctrl-C. Every spawned job is stopped on exit."""
    server, url = build_ui_server(
        project_config=project_config,
        project_root=project_root,
        metrics=metrics,
        internal_manager=internal_manager,
        initial_window=initial_window,
        profile=profile,
        echo=echo,
        tune_url_timeout=tune_url_timeout,
        form_meta=form_meta,
        profiles_config=profiles_config,
    )
    echo(f"  UI: {url}")
    echo("  Open the URL above if no browser opens. Ctrl-C to stop.")
    if open_browser:
        try:
            with _quiet_stderr():
                webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        echo("")
        echo("  Stopping — terminating any jobs the UI spawned…")
    finally:
        server.jobs.shutdown()
        server.server_close()
        echo("  Stopped.")

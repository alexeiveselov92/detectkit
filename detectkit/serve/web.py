"""The platform's web pages (RFC 0001 phase 4b, read side).

``dtk serve`` serves the ``dtk ui`` frontend — the same committed bundle — in its
*platform* mode: the page reads ``/api/v1`` instead of the local ``dtk ui``
routes and switches between projects. With ``--enable-writes`` the viewer's role
turns actions on (phase 4c·2); with ``--config-writes`` the editor saves through
the config store (a pull request, or the file in place). One page per project, so a link names what it shows::

    GET /ui                -> 307 to the first project's page
    GET /ui/{project}      the overview + detail for one project (?window= presets)

The page sits behind the same bearer gate as ``/mcp`` and ``/api/v1``, and every
read it makes goes through ``/api/v1``: a browser reaches it through a front
proxy that adds the bearer (or with ``--insecure-no-auth`` on loopback, for a
trial). The person's own identity is phase 4e.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, MutableMapping
from typing import Any
from urllib.parse import parse_qs, parse_qsl, quote, unquote

from detectkit import __version__
from detectkit.control import queries as q
from detectkit.control.errors import ControlError, NotFoundError
from detectkit.control.registry import ProjectRegistry
from detectkit.control.time_range import is_window
from detectkit.serve.api_v1 import PREFIX as API_PREFIX
from detectkit.serve.settings import ServeSettings
from detectkit.utils.datetime_utils import now_utc_naive
from detectkit.utils.json_utils import json_dumps_sorted

Scope = MutableMapping[str, Any]

PREFIX = "/ui"
_APP_FILES = frozenset({"manifest.webmanifest", "icon-192.png", "icon-512.png"})
TUNE_PREFIX = "/tune"  # the tune cockpit (RFC 0001 4d), served by the same handler
DEFAULT_WINDOW = "7d"


def boot_payload(
    registry: ProjectRegistry,
    project: str,
    window: str,
    *,
    overview: bool = False,
    writes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The page's boot data: the project's metric list plus where its reads live.

    Built from :func:`~detectkit.control.queries.metric_entries` — config only, no
    state database — so the page renders its table at once and fills each row
    from ``/api/v1/…/status``.
    """
    handle = registry.get(project)
    metrics = q.metric_entries(handle)
    payload: dict[str, Any] = {
        "project": project,
        "initial_window": window,
        "version": __version__,
        "metrics": metrics,
        "generated_at": int(now_utc_naive().timestamp() * 1000),
        "platform": {
            "projects": list(registry.names),
            "api_base": f"{API_PREFIX}/projects/{quote(project, safe='')}",
            "ui_base": f"{PREFIX}/",
            "tune_base": f"{TUNE_PREFIX}/",
        },
    }
    if writes is not None:
        # --enable-writes: the viewer's role decides which actions the page shows
        # (RFC 0001 4c·2). The server checks the role again on every action.
        payload["platform"]["writes"] = writes
        if writes.get("config_writes") and handle.profiles_config is not None:
            # The editor's pickers (4c·2b): channel names + types, profile names.
            # Never a channel's config: webhook URLs and tokens stay on the server.
            from detectkit.control.drafts import build_form_meta  # noqa: PLC0415

            payload["form_meta"] = build_form_meta(handle.profiles_config)
    if overview:
        # The cache is on: the page reads every row in one request (…/overview),
        # then only the changes (?since=) — RFC 0001 4b·2. Off, the payload is as before.
        payload["platform"]["overview"] = True
    return payload


def _window(query_string: bytes) -> str:
    """``?window=`` when it is a valid window; anything else falls back to the default."""
    for key, value in parse_qsl(query_string.decode("latin-1")):
        if key == "window" and is_window(value, now_utc_naive()):
            return value
    return DEFAULT_WINDOW


class Web:
    """The ``/ui`` ASGI handler (mounted behind the bearer gate)."""

    def __init__(
        self,
        registry: ProjectRegistry,
        settings: ServeSettings,
        *,
        log: Callable[[str], None] | None = None,
        overview: bool = False,
        platform: Any = None,
    ) -> None:
        self._registry = registry
        self._settings = settings
        self._log = log or (lambda _line: None)
        self._overview = overview
        self._platform = platform  # a serve.platform.Platform with --enable-writes

    def _writes(self, identity: str | None) -> dict[str, Any] | None:
        """What the viewer may do: their role and the config-change mode, or ``None``."""
        if self._platform is None:
            return None
        from detectkit.control.actor import Actor  # noqa: PLC0415

        role = self._platform.roles.role_of(Actor(identity=identity, via="web"))
        store = self._platform.config_store
        return {
            "role": role.name if role is not None else None,
            "config_writes": store.mode if store is not None else None,
        }

    def _identity(self, scope: Scope) -> str | None:
        key = self._settings.identity_header_key
        if key is None:
            return None
        raw = dict(scope.get("headers") or []).get(key.encode("latin-1"))
        return (raw.decode("latin-1").strip() or None) if raw else None

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        import anyio  # noqa: PLC0415 - a dependency of the serve extra

        from detectkit.ui.html import render_ui_html  # noqa: PLC0415

        path: str = scope.get("path") or ""
        if scope.get("method") != "GET":
            await _reply(send, 405, b"method not allowed", "text/plain", allow="GET")
            return
        raw = scope.get("raw_path") or path.encode("utf-8")
        tune = path == TUNE_PREFIX or path.startswith(TUNE_PREFIX + "/")
        prefix = TUNE_PREFIX if tune else PREFIX
        rest = raw.decode("latin-1").split("?", 1)[0][len(prefix) :].strip("/")
        segments = [unquote(s) for s in rest.split("/")] if rest else []
        query = scope.get("query_string") or b""
        self._log(f"  [serve] GET {path} actor={self._identity(scope) or 'anonymous'}")
        if tune:
            await self._tune(scope, send, path, segments)
            return

        if not segments:
            names = self._registry.names
            if not names:
                await _reply(send, 404, b"no projects are served", "text/plain")
                return
            target = f"{PREFIX}/{quote(names[0], safe='')}"
            if query:
                target += "?" + query.decode("latin-1")
            await _reply(send, 307, b"", "text/plain", location=target)
            return
        if len(segments) == 2 and segments[1] in _APP_FILES:
            await self._app_file(send, segments[0], segments[1])
            return
        if len(segments) != 1:
            await _reply(send, 404, f"no such page: {path}".encode(), "text/plain")
            return

        project = segments[0]
        try:
            with anyio.fail_after(self._settings.tool_timeout):
                payload = await anyio.to_thread.run_sync(
                    functools.partial(
                        boot_payload,
                        self._registry,
                        project,
                        _window(query),
                        overview=self._overview,
                        writes=self._writes(self._identity(scope)),
                    ),
                    abandon_on_cancel=True,
                )
        except NotFoundError as exc:
            await _reply(send, 404, str(exc).encode(), "text/plain; charset=utf-8")
            return
        except ControlError as exc:
            await _reply(send, exc.http_status, str(exc).encode(), "text/plain; charset=utf-8")
            return
        except TimeoutError:
            await _reply(send, 504, b"the page did not build in time", "text/plain")
            return
        except Exception as exc:  # noqa: BLE001 - a page must answer, not drop the connection
            self._log(f"  [serve] 500 {path}: {type(exc).__name__}: {exc}")
            await _reply(send, 500, f"internal error: {type(exc).__name__}".encode(), "text/plain")
            return
        base = f"{PREFIX}/{quote(project, safe='')}/"
        html = render_ui_html(payload, manifest_href=f"{base}manifest.webmanifest", icon_base=base)
        await _reply(send, 200, html.encode("utf-8"), "text/html; charset=utf-8")

    async def _app_file(self, send: Any, project: str, name: str) -> None:
        """``/ui/{p}/manifest.webmanifest`` and the install icons (RFC 0004: a PWA)."""
        from detectkit.ui.html import icon_bytes, manifest_json  # noqa: PLC0415

        if project not in self._registry.names:
            await _reply(send, 404, f"unknown project: {project}".encode(), "text/plain")
            return
        if name == "manifest.webmanifest":
            # The scope is the start URL itself: "./" would resolve to ".../<p>/", which
            # the start URL (no trailing slash) is outside of, and Chrome drops it.
            root = f"{PREFIX}/{quote(project, safe='')}"
            body = manifest_json(project, start_url=root, scope=root)
            await _reply(send, 200, body.encode("utf-8"), "application/manifest+json")
            return
        await _reply(send, 200, icon_bytes(name), "image/png")

    async def _tune(self, scope: Scope, send: Any, path: str, segments: list[str]) -> None:
        """``/tune/{project}/{metric}``: the tune cockpit's data (RFC 0001 4d, RFC 0004).

        The cockpit lives in the metric page's Tune tab now: a plain visit (an old
        bookmark, a link from before v0.99) is sent there, and the tab reads
        ``?payload=1`` — the same payload, with the platform's buttons — as JSON.
        """
        import anyio  # noqa: PLC0415

        from detectkit.serve.tune_web import tune_payload  # noqa: PLC0415

        if len(segments) != 2:
            await _reply(send, 404, f"no such page: {path}".encode(), "text/plain")
            return
        project, metric = segments
        query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
        if query.get("payload", [""])[0] not in ("1", "true"):
            target = f"{PREFIX}/{quote(project, safe='')}?metric={quote(metric, safe='')}&tab=tune"
            await _reply(send, 307, b"", "text/plain", location=target)
            return
        try:
            with anyio.fail_after(self._settings.tool_timeout):
                payload = await anyio.to_thread.run_sync(
                    functools.partial(
                        tune_payload,
                        self._registry,
                        project,
                        metric,
                        writes=self._writes(self._identity(scope)),
                    ),
                    abandon_on_cancel=True,
                )
        except ControlError as exc:
            await _reply(send, exc.http_status, str(exc).encode(), "text/plain; charset=utf-8")
            return
        except TimeoutError:
            await _reply(send, 504, b"the page did not build in time", "text/plain")
            return
        except Exception as exc:  # noqa: BLE001 - a page must answer, not drop the connection
            self._log(f"  [serve] 500 {path}: {type(exc).__name__}: {exc}")
            await _reply(send, 500, f"internal error: {type(exc).__name__}".encode(), "text/plain")
            return
        if not payload.get("points"):
            body = f"{metric} has no datapoints yet: run the pipeline's load step first."
            await _reply(send, 409, body.encode(), "text/plain; charset=utf-8")
            return
        await _reply(send, 200, json_dumps_sorted(payload).encode("utf-8"), "application/json")


async def _reply(send: Any, status: int, body: bytes, content_type: str, **extra: str) -> None:
    headers = [
        (b"content-type", content_type.encode()),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
    ]
    headers += [(k.encode(), v.encode("latin-1")) for k, v in extra.items()]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})

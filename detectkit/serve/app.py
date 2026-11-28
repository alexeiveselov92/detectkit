"""The ``dtk serve`` ASGI app: ``/health`` + the bearer-guarded ``/mcp``.

One process, one address. Phase 2 of RFC 0001 serves the read-only MCP endpoint;
the web app and ``/api/v1`` join the same app in later phases.

**Auth: the trusted gateway.** ``/mcp`` requires ``Authorization: Bearer <token>``
matching ``DTK_SERVE_MCP_TOKEN`` (compared in constant time) — the credential the
MCP gateway presents. The gateway authenticates the *person* and forwards their
identity in the configured header, which this service then trusts. That is safe
only if nothing but the gateway can reach the service: deploy it behind a network
policy that admits the gateway alone.

``/health`` takes no auth and touches no database: the version and the configured
project names, for liveness/readiness probes.
"""

from __future__ import annotations

import hmac
import json
from collections.abc import Awaitable, Callable, MutableMapping
from contextlib import asynccontextmanager
from typing import Any

from detectkit import __version__
from detectkit.control.registry import ProjectRegistry
from detectkit.serve.mcp_app import build_hosted_mcp
from detectkit.serve.settings import ServeSettings

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


async def _send_json(send: Send, status: int, body: dict[str, Any], **headers: str) -> None:
    payload = json.dumps(body).encode("utf-8")
    raw = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())]
    raw += [(k.encode(), v.encode()) for k, v in headers.items()]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": payload})


class _Gate:
    """Pure-ASGI front: ``/health`` unauthenticated, everything else behind the bearer."""

    def __init__(self, app: ASGIApp, registry: ProjectRegistry, token: str | None) -> None:
        self._app = app
        self._registry = registry
        self._expected = f"Bearer {token}".encode() if token else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)  # lifespan
            return
        if scope.get("path") == "/health":
            await _send_json(
                send,
                200,
                {"status": "ok", "version": __version__, "projects": self._registry.names},
            )
            return
        if self._expected is not None:
            got = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(got, self._expected):
                await _send_json(
                    send,
                    401,
                    {"error": "unauthorized: a valid bearer token is required"},
                    **{"www-authenticate": 'Bearer realm="detectkit"'},
                )
                return
        await self._app(scope, receive, send)


def build_app(
    registry: ProjectRegistry,
    settings: ServeSettings,
    *,
    log: Callable[[str], None] | None = None,
) -> ASGIApp:
    """The whole ``dtk serve`` app (an ASGI callable)."""
    mcp_server = build_hosted_mcp(registry, settings, log=log)
    inner = mcp_server.streamable_http_app()

    # The stateless session manager must run for the app's lifetime; FastMCP's
    # own Starlette app wires that into its lifespan, which uvicorn drives.
    original = inner.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: Any) -> Any:
        try:
            async with original(app) as state:
                yield state
        finally:
            registry.close()

    inner.router.lifespan_context = lifespan
    token = None if settings.insecure_no_auth else settings.token
    return _Gate(inner, registry, token)

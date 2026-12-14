"""The ``dtk serve`` ASGI app: ``/health`` + the bearer-guarded ``/mcp`` and ``/api/v1``.

One process, one address. Phase 2 of RFC 0001 serves the read-only MCP endpoint;
phase 4a adds ``/api/v1``, the same reads as JSON over plain HTTP
(:mod:`detectkit.serve.api_v1`), behind the same bearer; phase 4b adds ``/ui``,
the ``dtk ui`` frontend reading that API (:mod:`detectkit.serve.web`).

**Auth: the trusted gateway.** ``/mcp``, ``/api/v1`` and ``/ui`` require ``Authorization: Bearer <token>``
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
from typing import TYPE_CHECKING, Any

from detectkit import __version__
from detectkit.control.registry import ProjectRegistry
from detectkit.serve.api_v1 import PREFIX as API_PREFIX
from detectkit.serve.api_v1 import ApiV1
from detectkit.serve.mcp_app import build_hosted_mcp
from detectkit.serve.settings import ServeSettings
from detectkit.serve.web import PREFIX as WEB_PREFIX
from detectkit.serve.web import TUNE_PREFIX, Web

if TYPE_CHECKING:
    from detectkit.serve.platform import Platform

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

    def __init__(
        self,
        app: ASGIApp,
        registry: ProjectRegistry,
        token: str | None,
        *,
        writes: bool,
        api: ASGIApp | None = None,
        web: ASGIApp | None = None,
        verifier: Any = None,
        assertion_header: str | None = None,
        identity_header: str | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._app = app
        # The browser path (RFC 0001 4e): a proxy's signed assertion instead of the bearer.
        self._verifier = verifier
        self._assertion_key = assertion_header.encode("latin-1") if assertion_header else None
        self._identity_key = identity_header.encode("latin-1") if identity_header else None
        self._log = log or (lambda _line: None)
        self._api = api
        self._web = web
        self._registry = registry
        self._expected = f"Bearer {token}".encode() if token else None
        self._writes = writes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)  # lifespan
            return
        if scope.get("path") == "/health":
            await _send_json(
                send,
                200,
                {
                    "status": "ok",
                    "version": __version__,
                    "projects": self._registry.names,
                    "writes": self._writes,
                    # The last known answer, never a probe: /health touches no DB.
                    "tables_ready": {
                        name: self._registry.get(name).tables_ready for name in self._registry.names
                    },
                },
            )
            return
        headers = dict(scope.get("headers") or [])
        assertion = headers.get(self._assertion_key) if self._assertion_key else None
        if assertion:
            who = await self._verify(assertion.decode("latin-1"))
            if who is None:
                await _send_json(
                    send,
                    401,
                    {"error": "unauthorized: the identity assertion did not verify"},
                )
                return
            # The verified person replaces whatever the request claimed in the identity
            # header, so no client can name someone else.
            assert self._identity_key is not None
            kept = [
                (k, v)
                for k, v in scope.get("headers") or []
                if k.lower() not in (self._identity_key, self._assertion_key)
            ]
            scope = {**scope, "headers": [*kept, (self._identity_key, who.encode("utf-8"))]}
        elif self._expected is not None:
            got = headers.get(b"authorization", b"")
            if not hmac.compare_digest(got, self._expected):
                await _send_json(
                    send,
                    401,
                    {"error": "unauthorized: a valid bearer token is required"},
                    **{"www-authenticate": 'Bearer realm="detectkit"'},
                )
                return
        path = scope.get("path") or ""
        if self._api is not None and (path == API_PREFIX or path.startswith(API_PREFIX + "/")):
            await self._api(scope, receive, send)
            return
        if self._web is not None and any(
            path == prefix or path.startswith(prefix + "/") for prefix in (WEB_PREFIX, TUNE_PREFIX)
        ):
            await self._web(scope, receive, send)
            return
        await self._app(scope, receive, send)

    async def _verify(self, token: str) -> str | None:
        """The person the assertion names, or ``None`` (logged) when it does not verify."""
        import anyio  # noqa: PLC0415 - a dependency of the serve extra

        from detectkit.serve.identity import IdentityError  # noqa: PLC0415

        try:
            # Off the event loop: a key fetch is network I/O.
            return str(await anyio.to_thread.run_sync(self._verifier.identity, token))
        except IdentityError as exc:
            self._log(f"  [serve] 401 identity assertion refused: {exc}")
            return None


def build_app(
    registry: ProjectRegistry,
    settings: ServeSettings,
    *,
    log: Callable[[str], None] | None = None,
) -> ASGIApp:
    """The whole ``dtk serve`` app (an ASGI callable).

    With ``settings.enable_writes`` it also builds the write side
    (:class:`~detectkit.serve.platform.Platform`): creates ``_dtk_jobs`` /
    ``_dtk_audit_log`` in every project's state database, registers the write
    tools, and runs the job-persistence loop for the app's lifetime.
    """
    platform = _build_platform(registry, settings, log) if settings.enable_writes else None
    for handle in registry.handles:  # the shared reads' memory budget (control/memo.py)
        handle.memo.max_bytes = settings.read_cache_mb * 2**20
    overview = None
    if settings.overview_refresh > 0:
        from detectkit.serve.overview_cache import OverviewCache  # noqa: PLC0415

        overview = OverviewCache(
            registry,
            refresh_seconds=settings.overview_refresh,
            log=log,
            warm_windows=settings.overview_windows,
            idle_seconds=settings.overview_idle,
            max_windows=settings.overview_max_windows,
        )
    mcp_server = build_hosted_mcp(registry, settings, log=log, platform=platform)
    inner = mcp_server.streamable_http_app()

    # The stateless session manager must run for the app's lifetime; FastMCP's
    # own Starlette app wires that into its lifespan, which uvicorn drives.
    original = inner.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: Any) -> Any:
        if platform is not None:
            platform.start()
        if overview is not None:
            overview.start()
        try:
            async with original(app) as state:
                yield state
        finally:
            if overview is not None:
                overview.shutdown()
            if platform is not None:
                platform.shutdown()
            registry.close()

    inner.router.lifespan_context = lifespan
    token = None if settings.insecure_no_auth else settings.token
    api = ApiV1(registry, settings, platform=platform, overview=overview, log=log)
    web = Web(registry, settings, log=log, overview=overview is not None, platform=platform)
    verifier = None
    if settings.identity_jwt_header:
        from detectkit.serve.identity import AssertionVerifier  # noqa: PLC0415

        assert settings.identity_jwks_url and settings.identity_audience  # validated
        verifier = AssertionVerifier(
            jwks_url=settings.identity_jwks_url,
            audience=settings.identity_audience,
            issuer=settings.identity_issuer,
            claim=settings.identity_claim,
        )
    return _Gate(
        inner,
        registry,
        token,
        writes=platform is not None,
        api=api,
        web=web,
        verifier=verifier,
        assertion_header=settings.identity_jwt_header_key,
        identity_header=settings.identity_header_key,
        log=log,
    )


def _build_platform(
    registry: ProjectRegistry, settings: ServeSettings, log: Callable[[str], None] | None
) -> Platform:
    from detectkit.control.confirm import Confirmer  # noqa: PLC0415
    from detectkit.control.errors import ControlError  # noqa: PLC0415
    from detectkit.control.roles import RoleBook  # noqa: PLC0415
    from detectkit.serve.errors import ServeError  # noqa: PLC0415
    from detectkit.serve.platform import Platform, new_confirm_secret  # noqa: PLC0415

    secret = settings.token or new_confirm_secret()
    platform = Platform(
        registry,
        roles=RoleBook.from_env(),
        confirmer=Confirmer.from_secret(secret),
        log=log or (lambda line: print(line, flush=True)),
    )
    try:
        platform.prepare()
    except ControlError as exc:
        raise ServeError(f"--enable-writes: {exc}") from exc
    if settings.config_writes == "local":
        from detectkit.control.proposals import LocalStore  # noqa: PLC0415

        platform.config_store = LocalStore(platform.jobs_for)
    elif settings.config_writes == "pr":
        from detectkit.serve.forge import GitHubStore  # noqa: PLC0415

        default_path, per_project = settings.parsed_git_paths()
        assert settings.git_repo and settings.git_token
        try:
            store = GitHubStore(
                repo=settings.git_repo,
                token=settings.git_token,
                api_url=settings.git_api_url,
                base=settings.git_base,
                paths=per_project,
                default_path=default_path,
                log=log,
            )
            base = store.base_branch()  # fail fast on a bad token / repo
        except ControlError as exc:
            raise ServeError(f"--config-writes pr: {exc}") from exc
        platform.config_store = store
        (log or print)(f"  config writes: pull requests on {settings.git_repo} (base {base})")
    return platform

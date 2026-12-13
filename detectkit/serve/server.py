"""Run ``dtk serve``: open the projects, build the app, serve it with Uvicorn."""

from __future__ import annotations

import sys
from collections.abc import Callable

from detectkit.serve.errors import ServeDependencyMissing
from detectkit.serve.settings import ServeSettings


def _uvicorn_run() -> Callable[..., None]:
    try:
        import uvicorn  # noqa: PLC0415
    except ImportError as exc:
        raise ServeDependencyMissing(
            "dtk serve needs the serve extra — install it: pip install 'detectkit[serve]'"
        ) from exc
    return uvicorn.run


def run_serve(settings: ServeSettings, *, echo: Callable[[str], None] | None = None) -> None:
    """Serve until SIGINT/SIGTERM. Raises :class:`ServeError` when it can't start."""
    from detectkit.serve.app import build_app  # noqa: PLC0415
    from detectkit.serve.mcp_app import fastmcp_class  # noqa: PLC0415
    from detectkit.serve.projects import open_projects  # noqa: PLC0415

    say = echo or (lambda line: print(line, file=sys.stderr, flush=True))
    fastmcp_class()  # fail on a missing extra before opening any database
    run = _uvicorn_run()
    registry = open_projects(settings)
    app = build_app(registry, settings, log=say)
    auth = "none (insecure, loopback only)" if settings.insecure_no_auth else "bearer"
    if settings.identity_jwt_header:
        auth += f" or a verified {settings.identity_jwt_header} assertion"
    mode = "writes enabled" if settings.enable_writes else "read-only"
    say(
        f"dtk serve: http://{settings.host}:{settings.port}  /mcp ({mode})  /api/v1 (read-only)  /ui (read-only)  /health  "
        f"projects={','.join(registry.names)}  auth={auth}  "
        f"identity_header={settings.identity_header or '-'}"
    )
    if settings.enable_writes:
        from detectkit.control.roles import RoleBook  # noqa: PLC0415

        counts = RoleBook.from_env().counts()
        say(
            "  roles: "
            + "  ".join(f"{k}={v}" for k, v in counts.items())
            + "  (anyone else identified: reader; no identity: read-only)"
        )
    for row in registry.list_projects()["projects"]:
        say(
            f"  project {row['name']}: metrics={row['metric_count']} "
            f"tables_ready={row['tables_ready']} backend={row['backend_type']}"
        )
        error = registry.get(row["name"]).probe_error
        if error is not None:
            say(f"    can't read the state database: {error}")
    run(app, host=settings.host, port=settings.port, log_level="warning", lifespan="on")

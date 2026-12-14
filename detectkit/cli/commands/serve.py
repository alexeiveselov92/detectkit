"""Implementation of 'dtk serve' — the hosted platform (RFC 0001).

Imports only ``click`` at load time; :mod:`detectkit.serve` and the optional
``[serve]`` extra are imported inside :func:`run_serve_command`, so
``import detectkit.cli.main`` never pulls them in.
"""

from __future__ import annotations

from pathlib import Path

import click


def run_serve_command(
    *,
    projects: tuple[Path, ...],
    host: str,
    port: int,
    profile: str | None,
    select: str,
    identity_header: str | None,
    tool_timeout: float,
    identity_jwt_header: str | None = None,
    identity_jwks_url: str | None = None,
    identity_audience: str | None = None,
    identity_issuer: str | None = None,
    identity_claim: str = "email",
    insecure_no_auth: bool,
    overview_refresh: float = 0.0,
    overview_windows: tuple[str, ...] = ("7d",),
    overview_idle: float = 3600.0,
    overview_max_windows: int = 8,
    read_cache_mb: int = 256,
    allow_local_state: bool,
    enable_writes: bool = False,
    config_writes: str | None = None,
    git_repo: str | None = None,
    git_base: str | None = None,
    git_paths: tuple[str, ...] = (),
    git_api_url: str = "https://api.github.com",
) -> None:
    from detectkit.serve.errors import ServeError
    from detectkit.serve.server import run_serve
    from detectkit.serve.settings import GIT_TOKEN_ENV, ServeSettings, token_from_env

    if not projects:
        from detectkit.cli.commands.run import find_project_root

        root = find_project_root()
        if root is None:
            raise click.ClickException(
                "no project given and the current directory is not inside one: "
                "pass --project (or set DTK_SERVE_PROJECTS)"
            )
        projects = (root,)
    try:
        settings = ServeSettings(
            projects=tuple(projects),
            host=host,
            port=port,
            profile=profile,
            select=select,
            identity_header=identity_header,
            identity_jwt_header=identity_jwt_header,
            identity_jwks_url=identity_jwks_url,
            identity_audience=identity_audience,
            identity_issuer=identity_issuer,
            identity_claim=identity_claim,
            token=token_from_env(),
            insecure_no_auth=insecure_no_auth,
            allow_local_state=allow_local_state,
            tool_timeout=tool_timeout,
            overview_refresh=overview_refresh,
            overview_windows=overview_windows,
            overview_idle=overview_idle,
            overview_max_windows=overview_max_windows,
            read_cache_mb=read_cache_mb,
            enable_writes=enable_writes,
            config_writes=config_writes,
            git_repo=git_repo,
            git_token=token_from_env(GIT_TOKEN_ENV),
            git_base=git_base,
            git_paths=tuple(git_paths),
            git_api_url=git_api_url,
        )
        run_serve(settings, echo=click.echo)
    except ServeError as exc:
        raise click.ClickException(str(exc)) from exc

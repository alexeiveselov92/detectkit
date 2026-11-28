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
    insecure_no_auth: bool,
    allow_local_state: bool,
    enable_writes: bool = False,
) -> None:
    from detectkit.serve.errors import ServeError
    from detectkit.serve.server import run_serve
    from detectkit.serve.settings import ServeSettings, token_from_env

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
            token=token_from_env(),
            insecure_no_auth=insecure_no_auth,
            allow_local_state=allow_local_state,
            tool_timeout=tool_timeout,
            enable_writes=enable_writes,
        )
        run_serve(settings, echo=click.echo)
    except ServeError as exc:
        raise click.ClickException(str(exc)) from exc

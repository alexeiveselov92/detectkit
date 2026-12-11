"""Implementation of 'dtk mcp' — the read-only Model Context Protocol server.

Isolated from the load/detect/alert pipeline: this module imports only
``click`` at load time. Everything else — :mod:`detectkit.mcp.server` and the
optional ``mcp`` SDK it lazily guards — is imported inside :func:`run_mcp`'s
body, so `import detectkit.cli.commands.mcp` never pulls in the SDK either.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import click


def run_mcp(*, project_dir: str | None, select: str, profile: str | None) -> None:
    """Resolve the project and serve the read-only MCP server over stdio.

    Args:
        project_dir: Explicit project directory (searched upward for
            ``detectkit_project.yml``). Falls back to ``$DETECTKIT_PROJECT_DIR``,
            then to searching upward from the current directory.
        select: Selector scoping which metrics the server exposes.
        profile: Profile name to use (defaults to the project's
            ``default_profile``).
    """
    from detectkit.mcp.errors import McpError
    from detectkit.mcp.server import run_server

    try:
        run_server(project_dir=project_dir, selector=select, profile=profile)
    except McpError as exc:
        raise click.ClickException(str(exc)) from exc


def mcp_server_config(
    *, project_dir: str | None, select: str, profile: str | None
) -> dict[str, Any]:
    """The ``mcpServers`` entry that starts this server, with absolute paths.

    The ``dtk`` next to the running interpreter when there is one (a virtualenv's
    ``bin/``), else the one on ``PATH``, else ``python -m detectkit.cli.main``. The
    project is the one ``dtk mcp`` would open from here, when there is one.
    """
    from detectkit.mcp.context import resolve_project_dir  # noqa: PLC0415
    from detectkit.mcp.errors import McpError  # noqa: PLC0415

    local = Path(sys.executable).with_name("dtk")
    found = str(local) if local.exists() else shutil.which("dtk")
    command, args = (
        (found, ["mcp"]) if found else (sys.executable, ["-m", "detectkit.cli.main", "mcp"])
    )
    try:
        args += ["--project-dir", str(resolve_project_dir(project_dir))]
    except McpError:
        pass  # no project here: the server starts with the guides only
    if select != "*":
        args += ["--select", select]
    if profile:
        args += ["--profile", profile]
    return {"mcpServers": {"detectkit": {"command": command, "args": args}}}


def print_mcp_config(*, project_dir: str | None, select: str, profile: str | None) -> None:
    """Print :func:`mcp_server_config` as JSON on stdout."""
    cfg = mcp_server_config(project_dir=project_dir, select=select, profile=profile)
    click.echo(json.dumps(cfg, indent=2))

"""``dtk serve`` settings: flags and environment variables, never project YAML.

12-factor by design — a container image is the deployment unit — so nothing here
reads or changes ``detectkit_project.yml``. The one secret, the bearer the
gateway presents, comes **only** from the environment (``DTK_SERVE_MCP_TOKEN``):
a flag would show up in process listings and shell history.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from detectkit.serve.errors import ServeError

TOKEN_ENV = "DTK_SERVE_MCP_TOKEN"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class ServeSettings:
    """Everything ``dtk serve`` needs to start, resolved and validated."""

    projects: tuple[Path, ...]
    host: str = "127.0.0.1"
    port: int = 8000
    profile: str | None = None
    select: str = "*"
    identity_header: str | None = None
    token: str | None = field(default=None, repr=False)
    insecure_no_auth: bool = False
    allow_local_state: bool = False
    tool_timeout: float = 60.0
    enable_writes: bool = False

    def __post_init__(self) -> None:
        if not self.projects:
            raise ServeError("no project given: pass --project (or set DTK_SERVE_PROJECTS)")
        if self.tool_timeout <= 0:
            raise ServeError("--tool-timeout must be positive")
        if self.insecure_no_auth:
            if self.host not in _LOOPBACK:
                raise ServeError(
                    "--insecure-no-auth is only allowed on a loopback host "
                    f"(127.0.0.1 / localhost / ::1), not {self.host!r}"
                )
        elif not self.token:
            raise ServeError(
                f"set {TOKEN_ENV} to the bearer token the MCP gateway sends "
                "(or pass --insecure-no-auth for a local trial on 127.0.0.1)"
            )
        if self.enable_writes:
            if not self.identity_header:
                raise ServeError(
                    "--enable-writes needs --identity-header: every action is checked "
                    "against the person the gateway names"
                )
            if self.allow_local_state:
                raise ServeError(
                    "--enable-writes can't use a local DuckDB state file: the jobs it "
                    "starts must write the same file this server holds open"
                )

    @property
    def identity_header_key(self) -> str | None:
        """The identity header, lowercased (ASGI header names are lowercase)."""
        return self.identity_header.lower() if self.identity_header else None


def token_from_env() -> str | None:
    value = os.environ.get(TOKEN_ENV, "").strip()
    return value or None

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
GIT_TOKEN_ENV = "DTK_SERVE_GIT_TOKEN"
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
    overview_refresh: float = 0.0  # seconds; 0 = no overview cache (RFC 0001 4b·2)
    enable_writes: bool = False
    config_writes: str | None = None  # None (off) | "pr" | "local"
    git_repo: str | None = None
    git_token: str | None = field(default=None, repr=False)
    git_base: str | None = None
    git_paths: tuple[str, ...] = ()
    git_api_url: str = "https://api.github.com"

    def __post_init__(self) -> None:
        if not self.projects:
            raise ServeError("no project given: pass --project (or set DTK_SERVE_PROJECTS)")
        if self.tool_timeout <= 0:
            raise ServeError("--tool-timeout must be positive")
        if self.overview_refresh < 0 or 0 < self.overview_refresh < 1:
            raise ServeError("--overview-refresh must be 0 (off) or at least 1 second")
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
        if self.config_writes is not None:
            if self.config_writes not in ("pr", "local"):
                raise ServeError("--config-writes must be 'pr' or 'local'")
            if not self.enable_writes:
                raise ServeError("--config-writes needs --enable-writes")
            if self.config_writes == "pr":
                if not self.git_repo:
                    raise ServeError("--config-writes pr needs --git-repo OWNER/NAME")
                if not self.git_token:
                    raise ServeError(
                        f"--config-writes pr needs {GIT_TOKEN_ENV}: the bot account's token "
                        "that opens the pull requests"
                    )
        self.parsed_git_paths()  # validate early

    @property
    def identity_header_key(self) -> str | None:
        """The identity header, lowercased (ASGI header names are lowercase)."""
        return self.identity_header.lower() if self.identity_header else None

    def parsed_git_paths(self) -> tuple[str, dict[str, str]]:
        """``(default_prefix, {project: prefix})`` from ``--git-path`` values.

        A bare value is the repository folder holding every project (one project:
        where it lives in the repo); ``name=folder`` sets one project's folder.
        """
        default = ""
        per: dict[str, str] = {}
        for raw in self.git_paths:
            if "=" in raw:
                name, _, prefix = raw.partition("=")
                if not name.strip():
                    raise ServeError(f"--git-path {raw!r}: empty project name")
                per[name.strip()] = prefix.strip().strip("/")
            else:
                default = raw.strip().strip("/")
        return default, per


def token_from_env(name: str = TOKEN_ENV) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None

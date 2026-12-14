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


def _loopback_url(url: str) -> bool:
    from urllib.parse import urlparse  # noqa: PLC0415

    parsed = urlparse(url)
    return parsed.scheme == "http" and (parsed.hostname or "") in _LOOPBACK


@dataclass(frozen=True)
class ServeSettings:
    """Everything ``dtk serve`` needs to start, resolved and validated."""

    projects: tuple[Path, ...]
    host: str = "127.0.0.1"
    port: int = 8000
    profile: str | None = None
    select: str = "*"
    identity_header: str | None = None
    # The browser path (RFC 0001 4e): a sign-in proxy's signed identity assertion.
    identity_jwt_header: str | None = None
    identity_jwks_url: str | None = None
    identity_audience: str | None = None
    identity_issuer: str | None = None
    identity_claim: str = "email"
    token: str | None = field(default=None, repr=False)
    insecure_no_auth: bool = False
    allow_local_state: bool = False
    tool_timeout: float = 60.0
    overview_refresh: float = 0.0  # seconds; 0 = no overview cache (RFC 0001 4b·2)
    overview_windows: tuple[str, ...] = ("7d",)  # always kept warm
    overview_idle: float = 3600.0  # seconds an on-demand window outlives its last viewer
    overview_max_windows: int = 8  # on-demand windows kept at once
    read_cache_mb: int = 256  # per project: answers shared by every viewer (control/memo.py)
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
        _check_overview(self.overview_windows, self.overview_idle, self.overview_max_windows)
        if self.read_cache_mb < 0:
            raise ServeError("--read-cache-mb must be 0 (off) or more")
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
        if self.identity_jwt_header:
            if not self.identity_jwks_url or not self.identity_audience:
                raise ServeError(
                    "--identity-jwt-header needs --identity-jwks-url and --identity-audience: "
                    "the assertion is verified against the proxy's keys and this app's audience"
                )
            if not self.identity_jwks_url.startswith("https://") and not _loopback_url(
                self.identity_jwks_url
            ):
                raise ServeError("--identity-jwks-url must be https:// (or a loopback http://)")
            if not self.identity_header:
                raise ServeError(
                    "--identity-jwt-header needs --identity-header: the verified person is "
                    "passed on in that header, replacing whatever the request sent"
                )
            if self.identity_jwt_header.lower() == self.identity_header.lower():
                raise ServeError("--identity-jwt-header and --identity-header must differ")
        elif self.identity_jwks_url or self.identity_audience or self.identity_issuer:
            raise ServeError(
                "--identity-jwks-url / --identity-audience / --identity-issuer need "
                "--identity-jwt-header"
            )
        if self.enable_writes:
            if not self.identity_header:
                raise ServeError(
                    "--enable-writes needs --identity-header: every action is checked "
                    "against the person the gateway names"
                )
            if self.allow_local_state:
                raise ServeError(
                    "--enable-writes can't use a local DuckDB or SQLite state file: the jobs it "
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
    def identity_jwt_header_key(self) -> str | None:
        """The assertion header, lowercased; ``None`` when the browser path is off."""
        return self.identity_jwt_header.lower() if self.identity_jwt_header else None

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


def _check_overview(windows: tuple[str, ...], idle: float, max_windows: int) -> None:
    """Refuse an overview-cache setting the cache couldn't use."""
    from detectkit.control.time_range import WindowError, parse_window  # noqa: PLC0415
    from detectkit.utils.datetime_utils import now_utc_naive  # noqa: PLC0415

    if not windows:
        raise ServeError("--overview-windows needs at least one window, e.g. 7d")
    for window in windows:
        try:
            parse_window(window, now_utc_naive())
        except WindowError as exc:
            raise ServeError(f"--overview-windows: {exc}") from exc
    if idle < 60:
        raise ServeError("--overview-idle must be at least 60 seconds")
    if max_windows < 1:
        raise ServeError("--overview-max-windows must be at least 1")


def token_from_env(name: str = TOKEN_ENV) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None

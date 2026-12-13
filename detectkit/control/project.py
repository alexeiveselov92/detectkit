"""One detectkit project as the control layer sees it.

A :class:`ProjectHandle` bundles everything a query or an action needs about
one project: its root and config, the metrics in scope, the internal-tables
manager over its state database, and the lock that serializes access to that
manager's single connection. Every query and action takes a handle explicitly
instead of reading a server's globals — that is what makes the layer
project-aware: the hosted ``dtk serve`` (RFC 0001) holds several handles and
picks one per request, while ``dtk ui`` and ``dtk mcp`` each hold one.

:func:`load_project` builds a **read-only** handle (no DDL, and connecting
can't create a database, schema or DuckDB file) — the shape ``dtk mcp`` has
always used. ``dtk ui`` builds its handle from the read-write manager its
command already opened.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from detectkit.cli.commands.run import select_metrics
from detectkit.config.metric_config import MetricConfig
from detectkit.config.profile import ProfileConfig, ProfilesConfig
from detectkit.config.project_config import ProjectConfig
from detectkit.control.errors import ControlError, InvalidRequestError, NotFoundError, NotReadyError
from detectkit.control.memo import ReadMemo
from detectkit.database.internal_tables import InternalTablesManager
from detectkit.database.tables import TABLE_DATAPOINTS

if TYPE_CHECKING:
    from detectkit.control.actions import ActionEvent

MetricEntry = tuple[Path, MetricConfig]


@dataclass
class ProjectHandle:
    """Everything a control-layer call needs about one project.

    ``internal`` is ``None`` only in the degraded "no state database yet" shape
    (see :func:`load_project`); DB-touching calls go through
    :meth:`require_internal`, which raises :class:`NotReadyError` there.
    ``selector`` is the access scope the handle was opened with: a metric outside
    it is refused by :meth:`require_metric`, never silently widened.
    ``on_action`` receives one :class:`~detectkit.control.actions.ActionEvent`
    per completed action — the seam the hosted platform's audit log plugs into.

    Readiness is not frozen at start-up. A handle opened before its state was
    there (no ``dtk run`` yet, the database down, a grant not yet in place)
    checks again on use — :meth:`refresh_ready`, at most once per
    :attr:`PROBE_INTERVAL_SECONDS` — so a long-lived server heals by itself once
    the tables appear, instead of answering "no data yet" until it is restarted.
    ``reopen`` rebuilds the manager when there was none (a DuckDB state file that
    didn't exist yet); ``clock`` is the probe throttle's time source.
    """

    PROBE_INTERVAL_SECONDS: ClassVar[float] = 10.0

    project_root: Path
    project_config: ProjectConfig
    profiles_config: ProfilesConfig | None
    internal: InternalTablesManager | None
    profile_name: str | None
    selector: str
    metrics_by_name: dict[str, MetricEntry]
    tables_ready: bool
    lock: threading.Lock = field(default_factory=threading.Lock)
    on_action: Callable[[ActionEvent], None] | None = None
    reopen: Callable[[], InternalTablesManager] | None = field(default=None, repr=False)
    clock: Callable[[], float] = field(default=time.monotonic, repr=False)
    _next_probe: float = field(default=float("-inf"), init=False, repr=False)
    #: Why the last probe failed, when it raised (a refused password, a setting the
    #: database user may not change, a host that doesn't answer); ``None`` when the
    #: tables were simply missing, or once they could be read.
    probe_error: str | None = field(default=None, init=False)
    _probe_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    #: Computed reads shared by every viewer until the pipeline touches the metric
    #: again (``control/memo.py``).
    memo: ReadMemo = field(default_factory=ReadMemo, init=False, repr=False)

    @property
    def name(self) -> str:
        return self.project_config.name

    @property
    def metric_names(self) -> set[str]:
        return set(self.metrics_by_name)

    @property
    def metrics(self) -> list[MetricEntry]:
        """The in-scope ``(path, config)`` entries, in their stored order."""
        return list(self.metrics_by_name.values())

    def replace_metrics(self, entries: list[MetricEntry]) -> None:
        """Swap the in-scope metric list atomically (readers keep the old dict)."""
        self.metrics_by_name = {config.name: (path, config) for path, config in entries}

    def find_metric(self, name: str) -> MetricEntry | None:
        return self.metrics_by_name.get(name)

    def abs_path(self, path: Path) -> Path:
        """Metric paths may be project-root-relative; resolve one for file I/O."""
        return path if path.is_absolute() else self.project_root / path

    def require_metric(self, name: str) -> MetricEntry:
        """The ``(path, config)`` for *name*, or a clear error outside the scope."""
        entry = self.metrics_by_name.get(name)
        if entry is not None:
            return entry
        known = sorted(self.metric_names)
        if known:
            shown = ", ".join(known[:20]) + (", …" if len(known) > 20 else "")
            detail = f"Known metrics: [{shown}]"
        else:
            detail = "No metrics matched at startup."
        raise NotFoundError(
            f"Metric {name!r} is not in this server's selected scope "
            f"({self.selector!r}). {detail}"
        )

    def require_internal(self) -> InternalTablesManager:
        """The internal-tables manager, or :class:`NotReadyError` ("no data yet").

        Covers both causes with one message — the tables are missing from a
        reachable database, or the state database itself isn't reachable / not
        created — and narrows ``InternalTablesManager | None`` for the caller.
        """
        if self.refresh_ready() and self.internal is not None:
            return self.internal
        if self.probe_error is not None:
            # The database answered with an error: say it, instead of sending the
            # reader off to run `dtk run` against a project that already has data.
            raise NotReadyError(
                f"Can't read the state database: {self.probe_error}. The server "
                f"checks again on the next request (at most every "
                f"{self.PROBE_INTERVAL_SECONDS:g} s), so no restart is needed."
            )
        if self.internal is None:
            reason = "the state database is not reachable or hasn't been created yet"
        else:
            reason = "the internal tables don't exist or can't be read"
        raise NotReadyError(
            f"No data yet — {reason}. This is a read-only server (it "
            "never runs DDL); run `dtk run` for this project first. The server "
            f"checks again on the next request (at most every "
            f"{self.PROBE_INTERVAL_SECONDS:g} s), so no restart is needed."
        )

    def refresh_ready(self) -> bool:
        """Whether the state tables can be read, probing again if they couldn't.

        Once ready, a handle stays ready (a later outage is a query error, not
        "no data yet"). Until then each call past the throttle reopens the
        manager if there is none (``reopen``) and probes the tables under
        :attr:`lock`. Callers must not hold :attr:`lock` — none does: every
        query asks for the manager first and takes the lock after.
        """
        if self.tables_ready and self.internal is not None:
            return True
        with self._probe_lock:
            now = self.clock()
            if now < self._next_probe:
                return False
            self._next_probe = now + self.PROBE_INTERVAL_SECONDS
        with self.lock:
            if self.internal is None:
                if self.reopen is None:
                    return False
                try:
                    self.internal = self.reopen()
                except Exception as exc:  # noqa: BLE001 - still not there: "not ready", not a crash
                    # A state file that doesn't exist yet is the expected "run dtk run
                    # first" case; anything else is an error worth naming.
                    missing = isinstance(exc, FileNotFoundError)
                    self.probe_error = None if missing else error_summary(exc)
                    return False
            ready, self.probe_error = probe_tables(self.internal)
            self.tables_ready = ready
        return self.tables_ready

    def emit(self, event: ActionEvent) -> None:
        """Hand a completed action to :attr:`on_action`, if one is attached."""
        if self.on_action is not None:
            self.on_action(event)


def tables_ready(internal: InternalTablesManager) -> bool:
    """Whether the internal tables already exist (probed, never created)."""
    return probe_tables(internal)[0]


def probe_tables(internal: InternalTablesManager) -> tuple[bool, str | None]:
    """``(ready, error)``: whether the internal tables exist, and why the probe failed.

    ``error`` is ``None`` when the database answered (the tables exist, or simply
    don't yet) and a one-line summary when the probe raised, so a refused login or a
    forbidden setting reads as itself rather than as "no data yet".
    """
    manager = internal._manager  # noqa: SLF001 - same access pattern as tests/other callers
    try:
        return manager.table_exists(TABLE_DATAPOINTS, schema=manager.internal_location), None
    except Exception as exc:  # noqa: BLE001 - a probe failure reads as "not ready", not a crash
        return False, error_summary(exc)


def error_summary(exc: BaseException, limit: int = 300) -> str:
    """*exc*'s message on one line, without the stack trace a database appends, capped.

    ClickHouse puts the code on the first line and the reason on the next
    (``Code: 164.`` / ``DB::Exception: Cannot modify … (READONLY)``), so the lines up to
    ``Stack trace:`` are joined rather than only the first kept.
    """
    text = str(exc).split("Stack trace:", 1)[0]
    summary = " ".join(text.split()).rstrip(" .") or type(exc).__name__
    return summary if len(summary) <= limit else summary[: limit - 1] + "…"


def resolve_duckdb_path(profile_config: ProfileConfig, project_root: Path) -> ProfileConfig:
    """Absolutize a DuckDB profile's relative ``path`` against *project_root*.

    A process launched with no cwd guarantee (an MCP client, a container
    entrypoint) would otherwise resolve a relative ``path`` against wherever it
    happened to start — and could even *create* a stray state file there. Every
    other project-relative path (``metrics/``, ``incidents/``, …) resolves
    against the project root, so this does too. ``":memory:"``, ``"md:..."`` (a
    MotherDuck database name, not a path) and absolute paths pass through.
    Returns a **copy** — the original profile is shared state.
    """
    if profile_config.type not in ("duckdb", "sqlite") or not profile_config.path:
        return profile_config
    if profile_config.path == ":memory:" or profile_config.path.startswith("md:"):
        return profile_config
    raw_path = Path(profile_config.path)
    if raw_path.is_absolute():
        return profile_config
    return profile_config.model_copy(update={"path": str((project_root / raw_path).resolve())})


def is_duckdb_missing_state_file(profile_config: ProfileConfig, exc: Exception) -> bool:
    """Narrow match for DuckDB's "no such file, read-only attach" failure.

    The ONE expected failure of opening a file-backed DuckDB profile read-only
    before the state file exists (no ``dtk run`` yet). Matched on both the
    profile type and DuckDB's own "does not exist" wording: the same
    ``IOException`` type also covers real I/O failures on an existing file
    (permissions, corruption), which must still propagate.
    """
    if profile_config.type == "sqlite":
        # A read-only open of a missing file: sqlite3 says "unable to open database file".
        return isinstance(exc, sqlite3.OperationalError) and "unable to open" in str(exc)
    if profile_config.type != "duckdb":
        return False
    try:
        import duckdb  # noqa: PLC0415 - optional dep, mirrors DuckDBDatabaseManager's lazy import
    except ImportError:
        return False
    return isinstance(exc, duckdb.IOException) and "does not exist" in str(exc)


def load_project(*, project_root: Path, selector: str, profile: str | None) -> ProjectHandle:
    """Open *project_root* as a **read-only** :class:`ProjectHandle`.

    Mirrors ``dtk run``'s build order (project config → metric selection →
    ``profiles.yml`` → database manager → :class:`InternalTablesManager`) but
    never calls ``ensure_tables()``, and builds the manager with
    ``ensure_locations=False`` so connecting can't create a database, schema or
    DuckDB file. Every failure raises a :class:`ControlError` with a clear
    message — except a file-backed DuckDB profile whose state file doesn't exist
    yet, which degrades to a handle with ``internal=None`` (the "no data yet"
    answer comes on first use, from :meth:`ProjectHandle.require_internal`).
    """
    project_config_path = project_root / "detectkit_project.yml"
    try:
        project_config = ProjectConfig.from_yaml_file(project_config_path)
    except Exception as exc:
        raise InvalidRequestError(f"Error loading {project_config_path}: {exc}") from exc

    try:
        selected = select_metrics(selector, project_root)
    except ValueError as exc:
        raise InvalidRequestError(f"Error in selector {selector!r}: {exc}") from exc
    metrics_by_name = {config.name: (path, config) for path, config in selected}

    profiles_path = project_root / "profiles.yml"
    if not profiles_path.exists():
        raise InvalidRequestError(f"profiles.yml not found (expected at {profiles_path})")
    try:
        profiles_config = ProfilesConfig.from_yaml(profiles_path)
    except Exception as exc:
        raise InvalidRequestError(f"Error loading profiles.yml: {exc}") from exc

    try:
        profile_config = profiles_config.get_profile(profile)
    except Exception as exc:
        raise InvalidRequestError(f"Error resolving profile {profile!r}: {exc}") from exc
    profile_config = resolve_duckdb_path(profile_config, project_root)

    common: dict[str, Any] = {
        "project_root": project_root,
        "project_config": project_config,
        "profiles_config": profiles_config,
        "profile_name": profile,
        "selector": selector,
        "metrics_by_name": metrics_by_name,
    }

    def open_manager() -> InternalTablesManager:
        return InternalTablesManager(profile_config.create_manager(ensure_locations=False))

    def reopen() -> InternalTablesManager:
        try:
            return open_manager()
        except Exception as exc:
            if is_duckdb_missing_state_file(profile_config, exc):
                raise FileNotFoundError(str(exc)) from exc  # not created yet, not an error
            raise

    try:
        internal = open_manager()
    except Exception as exc:
        if is_duckdb_missing_state_file(profile_config, exc):
            handle = ProjectHandle(internal=None, tables_ready=False, reopen=reopen, **common)
            handle.refresh_ready()  # starts the throttle: the next probe waits its interval
            return handle
        raise ControlError(f"Error creating database manager: {exc}") from exc

    handle = ProjectHandle(internal=internal, tables_ready=False, reopen=reopen, **common)
    handle.refresh_ready()
    return handle

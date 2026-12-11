"""Open the configured projects for ``dtk serve`` — read-only, fail fast.

Each project root is opened with the control layer's read-only
:func:`~detectkit.control.project.load_project` (no DDL; connecting can't create a
database, schema or file). Start-up fails on the first project that won't open,
rather than serving a half-configured platform.

**A local DuckDB file is refused as state.** It is single-writer: a long-lived
server holding it would fight the scheduler's ``dtk run`` for the file (the
run-then-look caveat). ``dtk serve`` needs a *served* state database —
ClickHouse, PostgreSQL, MySQL/MariaDB or MotherDuck (``md:``). The
``--allow-local-state`` escape hatch exists for a local trial only.
"""

from __future__ import annotations

from pathlib import Path

from detectkit.config.profile import ProfilesConfig
from detectkit.control.errors import ControlError
from detectkit.control.project import ProjectHandle, load_project
from detectkit.control.registry import ProjectRegistry
from detectkit.serve.errors import ServeError
from detectkit.serve.settings import ServeSettings

_MARKER = "detectkit_project.yml"


def _project_root(path: Path) -> Path:
    root = path.expanduser().resolve()
    if not (root / _MARKER).exists():
        raise ServeError(f"{root} is not a detectkit project (no {_MARKER})")
    return root


def _refuse_local_duckdb(root: Path, profile: str | None) -> None:
    profiles_path = root / "profiles.yml"
    if not profiles_path.exists():
        return  # load_project reports the missing file with its own message
    try:
        state = ProfilesConfig.from_yaml(profiles_path).get_profile(profile)
    except Exception:  # noqa: BLE001 - load_project reports it properly
        return
    if state.type == "sqlite":
        raise ServeError(
            f"project {root}: the state profile is a local SQLite file ({state.path!r}). "
            "A local file is one machine's state, not something a hosted server and a "
            "scheduler should share. Use a served state database (ClickHouse, "
            "PostgreSQL, MySQL/MariaDB, or MotherDuck `md:`), or pass "
            "--allow-local-state for a local trial."
        )
    if state.type == "duckdb" and not (state.path or "").startswith("md:"):
        raise ServeError(
            f"project {root}: the state profile is a local DuckDB file ({state.path!r}). "
            "A DuckDB file is single-writer, so a long-lived server would fight the "
            "scheduler's `dtk run` for it. Use a served state database (ClickHouse, "
            "PostgreSQL, MySQL/MariaDB, or MotherDuck `md:`), or pass "
            "--allow-local-state for a local trial."
        )


def open_projects(settings: ServeSettings) -> ProjectRegistry:
    """Open every configured project read-only; return the registry."""
    handles: list[ProjectHandle] = []
    try:
        for path in settings.projects:
            root = _project_root(path)
            if not settings.allow_local_state:
                _refuse_local_duckdb(root, settings.profile)
            try:
                handles.append(
                    load_project(
                        project_root=root, selector=settings.select, profile=settings.profile
                    )
                )
            except ControlError as exc:
                raise ServeError(f"project {root}: {exc}") from exc
        try:
            return ProjectRegistry(handles)
        except ControlError as exc:
            raise ServeError(str(exc)) from exc
    except ServeError:
        _close(handles)
        raise


def _close(handles: list[ProjectHandle]) -> None:
    for handle in handles:
        if handle.internal is not None:
            try:
                handle.internal._manager.close()  # noqa: SLF001 - the handle owns it
            except Exception:  # noqa: BLE001 - cleanup on a failed start must not mask it
                pass

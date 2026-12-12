"""Several projects behind one server: pick the handle a request names.

The hosted ``dtk serve`` (RFC 0001) serves *projects*, not a project: every query
and action takes a ``project`` argument, even when an installation has one. A
:class:`ProjectRegistry` holds one :class:`~detectkit.control.project.ProjectHandle`
per project, keyed by its ``detectkit_project.yml`` name, and resolves the name a
request carries — or the only project, when there is exactly one and the
request names none.
"""

from __future__ import annotations

from typing import Any

from detectkit import __version__
from detectkit.control.errors import InvalidRequestError, NotFoundError
from detectkit.control.project import ProjectHandle


class ProjectRegistry:
    """An ordered, name-unique set of project handles."""

    def __init__(self, handles: list[ProjectHandle]) -> None:
        if not handles:
            raise InvalidRequestError("no projects configured")
        by_name: dict[str, ProjectHandle] = {}
        for handle in handles:
            if handle.name in by_name:
                other = by_name[handle.name].project_root
                raise InvalidRequestError(
                    f"two projects share the name {handle.name!r} ({other} and "
                    f"{handle.project_root}); project names must be unique per server"
                )
            by_name[handle.name] = handle
        self._by_name = by_name

    @property
    def names(self) -> list[str]:
        return list(self._by_name)

    @property
    def handles(self) -> list[ProjectHandle]:
        return list(self._by_name.values())

    def get(self, name: str | None) -> ProjectHandle:
        """The handle for *name*; with ``None``, the only project (else an error)."""
        if name is None or name == "":
            if len(self._by_name) == 1:
                return next(iter(self._by_name.values()))
            raise InvalidRequestError(
                f"this server serves several projects; pass `project` "
                f"(one of: {', '.join(self.names)})"
            )
        handle = self._by_name.get(name)
        if handle is None:
            raise NotFoundError(f"unknown project {name!r} (known: {', '.join(self.names)})")
        return handle

    def list_projects(self) -> dict[str, Any]:
        """The agent-facing project list: what each project is and whether it has data."""
        rows = []
        for handle in self._by_name.values():
            profiles = handle.profiles_config
            profile = profiles.get_profile(handle.profile_name) if profiles is not None else None
            rows.append(
                {
                    "name": handle.name,
                    "metric_count": len(handle.metric_names),
                    "tables_ready": handle.refresh_ready(),
                    "backend_type": profile.type if profile is not None else None,
                    "selector": handle.selector,
                }
            )
        return {
            "detectkit_version": __version__,
            "count": len(rows),
            "default_project": rows[0]["name"] if len(rows) == 1 else None,
            "projects": rows,
        }

    def close(self) -> None:
        """Close every handle's state connection (best effort)."""
        for handle in self._by_name.values():
            internal = handle.internal
            if internal is None:
                continue
            try:
                internal._manager.close()  # noqa: SLF001 - the handle owns the manager
            except Exception:  # noqa: BLE001 - shutdown must not raise
                pass

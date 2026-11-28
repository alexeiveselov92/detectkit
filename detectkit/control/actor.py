"""Who performed an action, and through which door.

Every action in :mod:`detectkit.control.actions` takes an :class:`Actor`. Today
both doors are local, single-user tools (``dtk ui`` on ``127.0.0.1``, stdio
``dtk mcp``), so they pass :meth:`Actor.local`. The hosted ``dtk serve`` (RFC
0001, phase 3) builds one per request from the gateway's identity header and
checks its role before the action runs; the action records the actor in the
audit log through :attr:`ProjectHandle.on_action`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Via = Literal["web", "mcp", "api", "cli"]


@dataclass(frozen=True)
class Actor:
    """The person (or ``None`` for a local, unauthenticated tool) and the door."""

    identity: str | None
    via: Via

    @classmethod
    def local(cls, via: Via) -> Actor:
        """The operator of a local tool: no identity, trusted by construction."""
        return cls(identity=None, via=via)

    @property
    def display(self) -> str:
        """A short label for logs: ``alice@example.com via web`` / ``local via web``."""
        return f"{self.identity or 'local'} via {self.via}"

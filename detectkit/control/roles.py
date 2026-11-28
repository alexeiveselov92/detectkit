"""Who may do what: four ordered roles from email lists.

The hosted platform checks every action against the actor's role *inside*
detectkit (a gateway can narrow further with its tool selector, but never
widen). v1 roles are cumulative, each including the ones below:

- ``reader`` — anyone identified: every read (and, from phase 3c, incident labels);
- ``editor`` — may run ``load,detect`` (and, from phase 3b, propose config changes);
- ``operator`` — may also run the ``alert`` step, autotune and ``unlock``;
- ``admin`` — may also run ``clean --execute`` and delete metrics.

An actor with **no identity** (the gateway named no one) can read but not act.
Lists come from the environment (``DTK_SERVE_EDITORS`` / ``DTK_SERVE_OPERATORS`` /
``DTK_SERVE_ADMINS``, comma- or whitespace-separated emails, case-insensitive);
a person on several lists gets the highest role. Per-folder ownership waits for a
real need.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from enum import IntEnum

from detectkit.control.actor import Actor
from detectkit.control.errors import ForbiddenError

ROLE_ENV = {
    "editor": "DTK_SERVE_EDITORS",
    "operator": "DTK_SERVE_OPERATORS",
    "admin": "DTK_SERVE_ADMINS",
}


class Role(IntEnum):
    reader = 1
    editor = 2
    operator = 3
    admin = 4


def _emails(raw: str | None) -> frozenset[str]:
    return frozenset(e.lower() for e in re.split(r"[\s,;]+", raw or "") if e)


@dataclass(frozen=True)
class RoleBook:
    """The role lists, resolved once at start-up."""

    editors: frozenset[str] = field(default_factory=frozenset)
    operators: frozenset[str] = field(default_factory=frozenset)
    admins: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> RoleBook:
        env = os.environ if environ is None else environ
        return cls(
            editors=_emails(env.get(ROLE_ENV["editor"])),
            operators=_emails(env.get(ROLE_ENV["operator"])),
            admins=_emails(env.get(ROLE_ENV["admin"])),
        )

    def role_of(self, actor: Actor) -> Role | None:
        """The actor's role, or ``None`` when the actor has no identity."""
        if not actor.identity:
            return None
        who = actor.identity.strip().lower()
        if who in self.admins:
            return Role.admin
        if who in self.operators:
            return Role.operator
        if who in self.editors:
            return Role.editor
        return Role.reader

    def require(self, actor: Actor, needed: Role, action: str) -> Role:
        """The actor's role if it reaches *needed*; else :class:`ForbiddenError`."""
        role = self.role_of(actor)
        if role is None:
            raise ForbiddenError(
                f"{action} needs an identified person; this request carries no identity, "
                "so it is read-only"
            )
        if role < needed:
            raise ForbiddenError(
                f"{action} needs the {needed.name} role; {actor.identity} is {role.name}"
            )
        return role

    def counts(self) -> dict[str, int]:
        return {
            "editors": len(self.editors),
            "operators": len(self.operators),
            "admins": len(self.admins),
        }

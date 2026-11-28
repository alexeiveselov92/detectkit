"""Signed, short-lived confirmation tokens for two-step actions.

A dangerous action (``unlock``, ``clean``, later metric delete and alert
suppression) takes two calls: a ``preview_*`` that changes nothing, shows what
would change and returns a token, and the action itself, which requires that
token. The token is an HMAC over the action, project, target, the actor's
identity and an expiry, so it is **stateless** — any replica sharing the key can
verify it — and it can't be replayed for a different target, by a different
person, or after it expires.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

from detectkit.control.errors import InvalidRequestError

DEFAULT_TTL_SECONDS = 300


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass(frozen=True)
class Confirmer:
    """Issues and checks confirmation tokens with one HMAC key."""

    key: bytes
    ttl_seconds: int = DEFAULT_TTL_SECONDS

    @classmethod
    def from_secret(cls, secret: str, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> Confirmer:
        """Derive the key from a shared secret (labelled, so it never equals the secret)."""
        key = hashlib.sha256(b"detectkit-confirm:" + secret.encode()).digest()
        return cls(key=key, ttl_seconds=ttl_seconds)

    def _sign(self, body: bytes) -> str:
        return _b64(hmac.new(self.key, body, hashlib.sha256).digest())

    def issue(
        self, *, action: str, project: str, target: str, actor: str | None, now: float | None = None
    ) -> tuple[str, int]:
        """A token for exactly this (action, project, target, actor); returns ``(token, expires_at)``."""
        expires = int((time.time() if now is None else now) + self.ttl_seconds)
        body = json.dumps(
            {"a": action, "p": project, "t": target, "u": actor or "", "e": expires},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return f"{_b64(body)}.{self._sign(body)}", expires

    def check(
        self,
        token: object,
        *,
        action: str,
        project: str,
        target: str,
        actor: str | None,
        now: float | None = None,
    ) -> None:
        """Raise :class:`InvalidRequestError` unless *token* confirms exactly this action."""
        hint = f"call preview_{action} first and pass its confirmation token"
        if not isinstance(token, str) or "." not in token:
            raise InvalidRequestError(f"{action} needs a confirmation token: {hint}")
        body_b64, sig = token.rsplit(".", 1)
        try:
            body = _unb64(body_b64)
            claims = json.loads(body)
        except (ValueError, TypeError) as exc:
            raise InvalidRequestError(f"malformed confirmation token: {hint}") from exc
        if not hmac.compare_digest(sig, self._sign(body)):
            raise InvalidRequestError(f"invalid confirmation token: {hint}")
        expected = {"a": action, "p": project, "t": target, "u": actor or ""}
        if {k: claims.get(k) for k in expected} != expected:
            raise InvalidRequestError(
                f"this confirmation token was issued for a different {action} "
                f"(another target, project or person): {hint}"
            )
        if int(claims.get("e", 0)) < (time.time() if now is None else now):
            raise InvalidRequestError(f"the confirmation token expired: {hint}")

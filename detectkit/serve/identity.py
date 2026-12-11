"""The browser's identity from the front proxy's signed assertion (RFC 0001 4e).

A sign-in proxy in front of ``dtk serve`` (Cloudflare Access, Google IAP, Pomerium,
and others) signs people in and adds a **signed JWT** naming the person to every
request it forwards. ``dtk serve`` verifies that assertion against the proxy's
published keys (JWKS), its audience and, optionally, its issuer, and takes the
person from one claim (``email`` by default). A request carrying a valid assertion
needs no bearer token: this is the browser path. One carrying an invalid assertion
is refused outright, never downgraded to the bearer path.

The verified identity replaces whatever the request said in ``--identity-header``,
so every door (``/mcp``, ``/api/v1``, ``/ui``, ``/tune``) reads it as before and no
browser can name someone else. PyJWT (with ``cryptography``) comes with the ``serve``
extra; keys are cached and refetched when an unknown key id appears.
"""

from __future__ import annotations

from typing import Any

# Asymmetric only: an HMAC algorithm would let a key published as JWKS sign tokens.
ALGORITHMS = ("RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384")
LEEWAY_SECONDS = 30


class IdentityError(Exception):
    """The assertion did not verify (signature, audience, issuer, expiry or claim)."""


class AssertionVerifier:
    """Verify a proxy's signed identity assertion and return the person it names."""

    def __init__(
        self,
        *,
        jwks_url: str,
        audience: str,
        issuer: str | None = None,
        claim: str = "email",
        jwks_client: Any = None,
    ) -> None:
        import jwt  # noqa: PLC0415 - a dependency of the serve extra

        self._jwt = jwt
        self._audience = audience
        self._issuer = issuer
        self._claim = claim
        self._keys = jwks_client or jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=300)

    def identity(self, token: str) -> str:
        jwt = self._jwt
        try:
            key = self._keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                key,
                algorithms=list(ALGORITHMS),
                audience=self._audience,
                issuer=self._issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "aud"] + (["iss"] if self._issuer else [])},
            )
        except jwt.PyJWTError as exc:
            raise IdentityError(f"{type(exc).__name__}: {exc}") from exc
        value = claims.get(self._claim)
        if not isinstance(value, str) or not value.strip():
            raise IdentityError(f"the assertion has no {self._claim!r} claim")
        return value.strip()

"""The browser's identity from a sign-in proxy's signed assertion (RFC 0001 phase 4e).

A real RSA key signs real JWTs; the JWKS fetch is replaced by a stub that serves the
public key. Pinned here: a valid assertion passes without the bearer and names the
person (overriding any identity header the request sent); a bad signature, a wrong
audience or issuer, an expired token or a missing claim is a 401 and never falls back
to the bearer path; the bearer path is untouched; settings refuse half a setup.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")
jwt = pytest.importorskip("jwt")
pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from detectkit.control.registry import ProjectRegistry  # noqa: E402
from detectkit.database.duckdb_manager import DuckDBDatabaseManager  # noqa: E402
from detectkit.database.internal_tables import InternalTablesManager  # noqa: E402
from detectkit.serve import identity as identity_mod  # noqa: E402
from detectkit.serve.app import build_app  # noqa: E402
from detectkit.serve.errors import ServeError  # noqa: E402
from detectkit.serve.settings import ServeSettings  # noqa: E402
from tests.unit.test_serve_api import AUTH, HEADER, TOKEN, _handle, _seed  # noqa: E402

ASSERTION = "Cf-Access-Jwt-Assertion"
JWKS = "https://team.example/cdn-cgi/access/certs"
AUD = "app-aud-tag"
ISS = "https://team.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _Keys:
    """Stands in for PyJWKClient: the one signing key, whatever the kid."""

    def get_signing_key_from_jwt(self, token: str) -> Any:
        return jwt.PyJWK.from_dict(
            {**jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "kid": "k1"}
        )


def _token(key: Any = KEY, **over: Any) -> str:
    claims = {"email": "ed@x.io", "aud": AUD, "iss": ISS, "exp": int(time.time()) + 300}
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DTK_SERVE_EDITORS", "ed@x.io")
    real = identity_mod.AssertionVerifier.__init__

    def init(self: Any, **kw: Any) -> None:
        real(self, **{**kw, "jwks_client": _Keys()})

    monkeypatch.setattr(identity_mod.AssertionVerifier, "__init__", init)
    internal = InternalTablesManager(DuckDBDatabaseManager(path=":memory:"))
    internal.ensure_tables()
    _seed(internal, "orders")
    settings = ServeSettings(
        projects=(tmp_path,),
        token=TOKEN,
        identity_header=HEADER,
        identity_jwt_header=ASSERTION,
        identity_jwks_url=JWKS,
        identity_audience=AUD,
        identity_issuer=ISS,
        enable_writes=True,
    )
    log: list[str] = []
    app = build_app(ProjectRegistry([_handle(tmp_path, "alpha", internal)]), settings, log=log.append)
    with TestClient(app) as c:
        yield c, log


def test_a_verified_assertion_needs_no_bearer_and_names_the_person(client) -> None:
    c, log = client
    page = c.get("/ui/alpha", headers={ASSERTION: _token()})
    assert page.status_code == 200
    assert '"role": "editor"' in page.text or '"role":"editor"' in page.text
    assert any("actor=ed@x.io" in line for line in log)


def test_the_assertion_overrides_a_claimed_identity_header(client) -> None:
    c, log = client
    page = c.get("/ui/alpha", headers={ASSERTION: _token(email="rd@x.io"), HEADER: "ed@x.io"})
    assert page.status_code == 200
    assert '"role": "reader"' in page.text or '"role":"reader"' in page.text
    assert not any("actor=ed@x.io" in line for line in log)


@pytest.mark.parametrize(
    "token",
    [
        _token(key=OTHER),  # a key the proxy never published
        _token(aud="another-app"),
        _token(iss="https://evil.example"),
        _token(exp=int(time.time()) - 3600),
        _token(email=None),
        "not-a-jwt",
    ],
)
def test_a_bad_assertion_is_refused_even_with_the_bearer(client, token: str) -> None:
    c, log = client
    res = c.get("/ui/alpha", headers={**AUTH, ASSERTION: token})
    assert res.status_code == 401 and "did not verify" in res.json()["error"]
    assert any("identity assertion refused" in line for line in log)


def test_the_bearer_path_is_unchanged(client) -> None:
    c, _log = client
    assert c.get("/ui/alpha").status_code == 401
    page = c.get("/ui/alpha", headers={**AUTH, HEADER: "ed@x.io"})
    assert page.status_code == 200 and "editor" in page.text
    assert c.get("/health").status_code == 200


def test_settings_refuse_half_a_setup(tmp_path: Path) -> None:
    base: dict[str, Any] = {"projects": (tmp_path,), "token": TOKEN, "identity_header": HEADER}
    with pytest.raises(ServeError, match="needs --identity-jwks-url"):
        ServeSettings(**base, identity_jwt_header=ASSERTION)
    with pytest.raises(ServeError, match="https"):
        ServeSettings(
            **base, identity_jwt_header=ASSERTION, identity_jwks_url="http://x/", identity_audience=AUD
        )
    with pytest.raises(ServeError, match="needs --identity-header"):
        ServeSettings(
            projects=(tmp_path,),
            token=TOKEN,
            identity_jwt_header=ASSERTION,
            identity_jwks_url=JWKS,
            identity_audience=AUD,
        )
    with pytest.raises(ServeError, match="need --identity-jwt-header"):
        ServeSettings(**base, identity_audience=AUD)
    ok = ServeSettings(
        **base,
        identity_jwt_header=ASSERTION,
        identity_jwks_url="http://127.0.0.1:9/jwks",
        identity_audience=AUD,
    )
    assert ok.identity_jwt_header_key == ASSERTION.lower()

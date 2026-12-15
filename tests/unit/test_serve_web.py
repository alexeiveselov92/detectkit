"""Tests for ``dtk serve``'s ``/ui`` (RFC 0001 phase 4b): the web app, read side.

The page is the ``dtk ui`` bundle in platform mode: its boot payload names the
project's metrics and where its ``/api/v1`` reads live. Driven in-process over the
same two-project fixture as the ``/api/v1`` tests.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from detectkit.serve.web import boot_payload  # noqa: E402
from tests.unit.test_serve_api import AUTH, HEADER, api  # noqa: E402,F401


def _boot(html: str) -> dict[str, Any]:
    match = re.search(r"window\.__DTK_UI_PAYLOAD__ = (.*?);</script>", html, re.S)
    assert match, "boot payload not found"
    return json.loads(match.group(1).replace("<\\/", "</"))


def test_page_needs_the_bearer(api) -> None:
    client, _alpha, _log = api
    assert client.get("/ui/alpha").status_code == 401
    assert client.get("/ui").status_code == 401


def test_root_redirects_to_the_first_project_keeping_the_query(api) -> None:
    client, _alpha, _log = api
    res = client.get("/ui?window=30d", headers=AUTH, follow_redirects=False)
    assert res.status_code == 307
    assert res.headers["location"] == "/ui/alpha?window=30d"
    assert client.get("/ui/", headers=AUTH, follow_redirects=False).status_code == 307


def test_project_page_boots_platform_mode(api) -> None:
    client, _alpha, log = api
    res = client.get("/ui/alpha?window=30d", headers={**AUTH, HEADER: "ann@example.com"})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert res.headers["cache-control"] == "no-store"
    boot = _boot(res.text)
    assert boot["project"] == "alpha"
    assert boot["initial_window"] == "30d"
    assert [m["name"] for m in boot["metrics"]] == ["orders", "signups"]
    assert set(boot["metrics"][0]) == {
        "name",
        "dir",
        "file",
        "tags",
        "interval_seconds",
        "enabled",
        "description",
        "measure",
        "watch",
    }
    assert boot["metrics"][0]["watch"]["short"]
    assert boot["platform"] == {
        "projects": ["alpha", "beta"],
        "api_base": "/api/v1/projects/alpha",
        "ui_base": "/ui/",
        "tune_base": "/tune/",
    }
    assert "form_meta" not in boot  # no editor on a read-only page
    assert "window.__DTK_UI__" in res.text  # the committed bundle is inlined
    assert any("GET /ui/alpha" in line and "ann@example.com" in line for line in log)


def test_unknown_window_falls_back_to_the_default(api) -> None:
    client, _alpha, _log = api
    assert _boot(client.get("/ui/alpha?window=1y", headers=AUTH).text)["initial_window"] == "7d"


def test_a_project_without_state_still_renders(api) -> None:
    # The metric list is config-only; each row's /status read then reports the
    # missing state database on its own, as the dtk ui rows do.
    client, _alpha, _log = api
    res = client.get("/ui/beta", headers=AUTH)
    assert res.status_code == 200
    assert _boot(res.text)["platform"]["api_base"] == "/api/v1/projects/beta"


def test_the_rows_the_page_reads_come_from_api_v1(api) -> None:
    client, _alpha, _log = api
    boot = _boot(client.get("/ui/alpha", headers=AUTH).text)
    base = boot["platform"]["api_base"]
    status = client.get(f"{base}/metrics/orders/status?window=all", headers=AUTH)
    assert status.status_code == 200
    report = client.get(f"{base}/metrics/orders/report?window=all", headers=AUTH)
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/html")


@pytest.mark.parametrize(
    ("path", "status"),
    [("/ui/nope", 404), ("/ui/alpha/orders", 404)],
)
def test_unknown_pages_are_404(api, path: str, status: int) -> None:
    client, _alpha, _log = api
    assert client.get(path, headers=AUTH).status_code == status


@pytest.mark.parametrize("method", ["post", "put", "delete"])
def test_only_get(api, method: str) -> None:
    client, _alpha, _log = api
    res = getattr(client, method)("/ui/alpha", headers=AUTH)
    assert res.status_code == 405
    assert res.headers["allow"] == "GET"


def test_project_names_are_url_encoded_in_the_api_base(api) -> None:
    _client, alpha, _log = api

    class _Registry:
        names = ["a b/c"]

        def get(self, _name: str) -> Any:
            return alpha

    boot = boot_payload(_Registry(), "a b/c", "7d")  # type: ignore[arg-type]
    assert boot["platform"]["api_base"] == "/api/v1/projects/a%20b%2Fc"


def test_inline_payload_cannot_close_the_script(api) -> None:
    from detectkit.ui.html import render_ui_html

    html = render_ui_html({"project": "p", "metrics": [{"name": "</script><b>x"}]})
    assert "</script><b>x" not in html
    assert _boot(html)["metrics"][0]["name"] == "</script><b>x"


def test_the_app_installs_through_a_sign_in_gateway(api) -> None:
    """The page asks for its manifest with credentials and the manifest's scope holds
    its start URL, so the app installs behind a cookie-based sign-in proxy."""
    client, _alpha, _log = api
    page = client.get("/ui/alpha", headers=AUTH).text
    link = next(line for line in page.splitlines() if 'rel="manifest"' in line)
    assert 'href="/ui/alpha/manifest.webmanifest"' in link
    assert 'crossorigin="use-credentials"' in link
    res = client.get("/ui/alpha/manifest.webmanifest", headers=AUTH)
    assert res.status_code == 200
    manifest = res.json()
    assert manifest["start_url"] == "/ui/alpha"
    assert manifest["start_url"].startswith(manifest["scope"])

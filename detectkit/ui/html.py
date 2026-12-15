"""Render the ``dtk ui`` boot payload into a self-contained HTML shell.

Same delivery model as ``reporting/html_report.py`` and ``tuning/html.py``: one
HTML document with the renderer JS inlined (the committed ``assets/ui.js``
bundle) and the boot data baked in as a JS literal. Placeholders are
substituted with ``str.replace`` (NOT ``.format``) so literal ``{}`` in the
JS/CSS survive. The bundle assigns ``window.__DTK_UI__``. Unlike the report /
tune pages, no URLs are baked in here — the client reads ``token`` from
``location.search`` and builds every ``/api/...``/``/metric/...`` URL itself.
"""

from __future__ import annotations

import json
from html import escape
from importlib.resources import files
from urllib.parse import quote

from detectkit.reporting.theme import theme_head
from detectkit.utils.json_utils import json_dumps_sorted

# A small clay tile mirroring the brand mark (data-URI favicon, no network).
_FAVICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'"
    "%3E%3Crect width='32' height='32' rx='7' fill='%23d15b36'/%3E%3Cpolyline points="
    "'6,20 12,12 18,18 26,9' fill='none' stroke='%23fbf9f3' stroke-width='2.4' "
    "stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E"
)

_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<title>detectkit ui — __PROJECT__</title>
<link rel="icon" href="__FAVICON__" />
<link rel="manifest" href="__MANIFEST__" crossorigin="use-credentials" />
<link rel="apple-touch-icon" href="__ICON_BASE__icon-192.png" />
<meta name="theme-color" media="(prefers-color-scheme: light)" content="#f5f1e8" />
<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#1a1815" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="mobile-web-app-capable" content="yes" />
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;700&family=Schibsted+Grotesk:wght@400;500;600;700&display=swap" />
__THEME_HEAD__
</head>
<body>
<div id="dtk-ui"></div>
<script>window.__DTK_UI_PAYLOAD__ = __PAYLOAD__;</script>
<script>__UI_JS__</script>
<script>
(function(){
  var mount = document.getElementById('dtk-ui');
  try { window.__DTK_UI__.render(window.__DTK_UI_PAYLOAD__, mount); }
  catch (e) { mount.textContent = 'Failed to render UI: ' + e; }
})();
</script>
</body>
</html>
"""


def _ui_js() -> str:
    """Read the committed UI renderer bundle shipped in the wheel."""
    return (files("detectkit.ui") / "assets" / "ui.js").read_text(encoding="utf-8")


def manifest_json(project: str, token: str = "", start_url: str = "./", scope: str = "./") -> str:
    """The web app manifest (RFC 0004): installable, standalone, no service worker.

    ``dtk ui`` keeps its token in the start URL so the installed app opens signed
    in; ``dtk serve`` passes its ``/ui/<project>`` path (the gateway signs people in).
    """
    start = start_url
    if token:
        start = f"{start_url}?token={quote(token, safe='')}"
    icon_query = f"?token={quote(token, safe='')}" if token else ""
    return json.dumps(
        {
            "name": f"detectkit — {project}",
            "short_name": "detectkit",
            "start_url": start,
            "scope": scope,
            "display": "standalone",
            "background_color": "#f5f1e8",
            "theme_color": "#d15b36",
            "icons": [
                {
                    "src": f"icon-{size}.png{icon_query}",
                    "sizes": f"{size}x{size}",
                    "type": "image/png",
                    "purpose": "any",
                }
                for size in (192, 512)
            ],
        },
        ensure_ascii=False,
    )


def icon_bytes(name: str) -> bytes:
    """``icon-192.png`` / ``icon-512.png``: the install icons shipped in the wheel."""
    if name not in ("icon-192.png", "icon-512.png"):
        raise FileNotFoundError(name)
    return (files("detectkit.ui") / "assets" / name).read_bytes()


def render_ui_html(payload: dict, manifest_href: str = "", icon_base: str = "") -> str:
    """Build the self-contained UI shell HTML document for *payload*.

    Pure: no DB, no filesystem writes beyond reading the committed bundle. The
    caller (the server) serves the returned string directly.
    """
    project = escape(str(payload.get("project", "project")))
    html = _TEMPLATE
    html = html.replace("__PROJECT__", project)
    html = html.replace("__FAVICON__", _FAVICON)
    # The manifest and icons ride the page's own auth: dtk ui appends its token,
    # dtk serve its gateway path. Without a href the link points nowhere harmful.
    html = html.replace("__MANIFEST__", escape(manifest_href or "manifest.webmanifest"))
    html = html.replace("__ICON_BASE__", escape(icon_base))
    html = html.replace("__THEME_HEAD__", theme_head())
    # "</" -> "<\/" keeps a name holding "</script>" from closing the inline script
    # (the same JSON value; the page is served to many people under `dtk serve`).
    html = html.replace("__PAYLOAD__", json_dumps_sorted(payload).replace("</", "<\\/"))
    # JS last: its body must not be re-scanned for the other placeholders.
    html = html.replace("__UI_JS__", _ui_js())
    return html

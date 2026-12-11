"""The shared light/dark theme of the app pages (RFC 0004 phase 1, issue #226).

Every self-contained page (`dtk run --report`, `dtk tune`, `dtk ui`) inlines the
same theme head: one token file and a pre-paint boot script. No shell may carry
its own copy of the palette again.
"""

from __future__ import annotations

import re
from importlib.resources import files
from pathlib import Path

import pytest

from detectkit.reporting.html_report import render_report_html
from detectkit.reporting.theme import theme_head
from detectkit.tuning.html import render_tune_html
from detectkit.ui.html import render_ui_html

REPO = Path(__file__).resolve().parents[2]
ASSETS = files("detectkit.reporting") / "assets"


def _shells() -> dict[str, str]:
    return {
        "report": render_report_html({"metric": "m"}),
        "tune": render_tune_html({"metric": "m"}),
        "ui": render_ui_html({"project": "p"}),
    }


@pytest.mark.parametrize("name", ["report", "tune", "ui"])
def test_every_shell_inlines_the_one_theme_head(name: str) -> None:
    html = _shells()[name]
    head = html.split("</head>", 1)[0]
    assert theme_head() in head
    assert "__THEME_HEAD__" not in html
    # The boot script runs in <head>, before the body is parsed (no light flash).
    assert head.index("data-dtk-tokens") < head.index("<script>")


@pytest.mark.parametrize("name", ["report", "tune", "ui"])
def test_no_shell_copies_the_palette(name: str) -> None:
    html = _shells()[name]
    head = html.split("</head>", 1)[0].replace(theme_head(), "")
    assert not re.search(r"--paper\s*:", head), "palette copied into the shell"


def test_tokens_define_both_themes() -> None:
    css = (ASSETS / "tokens.css").read_text(encoding="utf-8")
    assert ":root {" in css
    assert ":root[data-theme='dark'] {" in css
    for name in ("--paper", "--surface", "--ink", "--text", "--clay", "--chart-bg"):
        assert f"{name}:" in css
    # Status colours keep one value in both themes (they match the alert channels).
    dark = css.split(":root[data-theme='dark']", 1)[1]
    for name in ("--st-anomaly:", "--st-recovery:", "--st-nodata:", "--st-error:"):
        assert name not in dark


def test_shipped_tokens_match_the_website_source() -> None:
    src = REPO / "website" / "src" / "styles" / "tokens.css"
    if not src.exists():  # an installed wheel has no website/
        pytest.skip("website sources not present")
    assert (ASSETS / "tokens.css").read_text(encoding="utf-8") == src.read_text(encoding="utf-8")


def test_boot_script_uses_the_documented_storage_key() -> None:
    boot = (ASSETS / "theme-boot.js").read_text(encoding="utf-8")
    assert '"dtk-theme"' in boot
    assert "data-dtk-shell" in boot
    assert "</script" not in boot

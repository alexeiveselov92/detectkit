"""The "Open in detectkit" link: an alert points at its metric in the project's web app.

Only when the project sets ``web_url`` (the web is deployed); unset, messages stay
byte-identical, so a project without a web never sends a dead link.
"""

from __future__ import annotations

import numpy as np
import pytest

from detectkit.alerting.channels.base import AlertData
from detectkit.alerting.channels.branding import WEB_LINK_LABEL
from detectkit.alerting.channels.webhook import WebhookChannel
from detectkit.config.project_config import ProjectConfig, metric_web_url, resolve_web_url
from detectkit.orchestration.task_manager._alert_step import _with_web_link


def _project(**kw: object) -> ProjectConfig:
    return ProjectConfig(name="shop", default_profile="x", **kw)


def test_unset_means_no_link() -> None:
    p = _project()
    assert p.web_url is None and p.metric_web_url("orders") is None
    links = {"Grafana": "https://grafana.example/d/1"}
    assert _with_web_link(links, p, "orders") is links  # untouched: byte-identical messages


def test_set_links_the_metric_with_names_escaped() -> None:
    p = _project(web_url="https://dtk.example.com/platform/")
    assert p.web_url == "https://dtk.example.com/platform"
    assert p.metric_web_url("orders a/b") == (
        "https://dtk.example.com/platform/ui/shop?metric=orders%20a%2Fb"
    )
    out = _with_web_link({"Grafana": "https://grafana.example/d/1"}, p, "orders")
    assert list(out) == ["Grafana", WEB_LINK_LABEL]
    assert out[WEB_LINK_LABEL] == "https://dtk.example.com/platform/ui/shop?metric=orders"


def test_a_block_label_of_the_same_name_wins() -> None:
    p = _project(web_url="https://dtk.example.com")
    mine = {WEB_LINK_LABEL: "https://elsewhere.example"}
    assert _with_web_link(mine, p, "orders") is mine


def test_env_variable_decides_where_the_link_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DTK_WEB_URL", raising=False)
    assert _project(web_url="${DTK_WEB_URL}").web_url is None  # not deployed here
    monkeypatch.setenv("DTK_WEB_URL", "")
    assert _project(web_url="${DTK_WEB_URL}").web_url is None
    monkeypatch.setenv("DTK_WEB_URL", "https://dtk.example.com")
    assert _project(web_url="${DTK_WEB_URL}").web_url == "https://dtk.example.com"


@pytest.mark.parametrize("bad", ["dtk.example.com", "ftp://x", 5])
def test_a_malformed_url_is_refused(bad: object) -> None:
    with pytest.raises(ValueError):
        resolve_web_url(bad)


def test_the_message_carries_the_link() -> None:
    url = metric_web_url("https://dtk.example.com", "shop", "orders")
    alert = AlertData(
        metric_name="orders",
        timestamp=np.datetime64("2026-01-01T12:00:00"),
        timezone="UTC",
        value=95.0,
        confidence_lower=70.0,
        confidence_upper=90.0,
        detector_name="mad",
        detector_params="{}",
        direction="up",
        severity=4.5,
        detection_metadata={},
        consecutive_count=1,
        links={WEB_LINK_LABEL: str(url)},
    )
    text = WebhookChannel(webhook_url="https://mm.example/hooks/x").build_payload(alert)
    body = text["attachments"][0]["text"]
    assert f"[{WEB_LINK_LABEL}]({url})" in body

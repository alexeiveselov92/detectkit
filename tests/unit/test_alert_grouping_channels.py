"""Alert grouping (RFC 0002 phase 4a): every channel's native default rendering.

A grouped alert carries the other members of its lineage family; each channel
draws an "Also alerting" / "Also recovered" section after Value / Expected and
before the links. With no group, every payload must be exactly as before.
"""

import dataclasses
import email
import json
from datetime import datetime
from typing import Any, Callable
from unittest.mock import Mock, patch

import pytest

from detectkit.alerting.channels.base import AlertData, GroupMember
from detectkit.alerting.channels.discord import DiscordChannel
from detectkit.alerting.channels.email import EmailChannel
from detectkit.alerting.channels.googlechat import GoogleChatChannel
from detectkit.alerting.channels.ntfy import NtfyChannel
from detectkit.alerting.channels.teams import TeamsChannel
from detectkit.alerting.channels.telegram import TelegramChannel
from detectkit.alerting.channels.webhook import WebhookChannel

DASHBOARD = "https://dash.example.com/purchases"


def _alert(metric: str = "purchases", **overrides: Any) -> AlertData:
    base: dict[str, Any] = {
        "metric_name": metric,
        "timestamp": datetime(2024, 1, 1, 12, 0, 0),
        "timezone": "UTC",
        "value": 95.0,
        "confidence_lower": 70.0,
        "confidence_upper": 90.0,
        "detector_name": "mad",
        "detector_params": '{"threshold": 3.0}',
        "direction": "above",
        "severity": 2.5,
        "detection_metadata": {},
        "consecutive_count": 3,
        "min_detectors": 1,
        "direction_policy": "same",
        "consecutive_required": 3,
        "detector_count": 1,
        "interval_seconds": 600,
        "onset_timestamp": datetime(2024, 1, 1, 11, 30, 0),
        "project_name": "demo",
        "dashboard_url": DASHBOARD,
    }
    base.update(overrides)
    return AlertData(**base)


def _members(**overrides: Any) -> list[GroupMember]:
    a = _alert("purchases_provider_a", value=40.0, **overrides)
    b = _alert("purchases_provider_b", value=30.0, **overrides)
    return [
        GroupMember(a, label="provider=a", deviation=0.35),
        GroupMember(b, label="provider=b", deviation=0.2),
    ]


def _grouped(recovery: bool = False, **overrides: Any) -> AlertData:
    extra = {"is_recovery": True} if recovery else {}
    lead = _alert(**extra, **overrides)
    return dataclasses.replace(
        lead, group=_members(**extra), group_family="purchases"  # type: ignore[arg-type]
    )


def _ungrouped(recovery: bool = False, **overrides: Any) -> AlertData:
    extra = {"is_recovery": True} if recovery else {}
    return _alert(**extra, **overrides)


# ---- renderers: AlertData -> serialized text of the native default rendering ----

_WEBHOOK_URLS = {
    "slack": "https://hooks.slack.com/services/T/B/x",
    "mattermost": "https://mm.example.com/hooks/abc",
}


def _render_webhook(url: str) -> Callable[[AlertData], str]:
    ch = WebhookChannel(webhook_url=url)
    return lambda a: json.dumps(ch.build_payload(a), sort_keys=False)


def _render_telegram(a: AlertData) -> str:
    ch = TelegramChannel(bot_token="t", chat_id="1")
    return ch._build_html_message(a)


def _render_email_html(a: AlertData) -> str:
    ch = EmailChannel(smtp_host="h", smtp_port=587, from_email="a@x.io", to_emails=["t@x.io"])
    return ch._build_html_body(a, ch.format_message(a))


def _render_discord(a: AlertData) -> str:
    return json.dumps(
        DiscordChannel(webhook_url="https://discord.com/api/webhooks/1/a")._build_embed(a)
    )


def _render_teams(a: AlertData) -> str:
    return json.dumps(TeamsChannel(webhook_url="https://example.com/flow").build_card(a))


def _render_googlechat(a: AlertData) -> str:
    return json.dumps(GoogleChatChannel(webhook_url="https://chat.example.com/w").build_payload(a))


def _render_ntfy(a: AlertData) -> str:
    ch = NtfyChannel(topic="t")
    with patch("detectkit.alerting.channels.ntfy.requests.post") as post:
        post.return_value = Mock(raise_for_status=Mock())
        assert ch.send(a)
    return str(post.call_args.kwargs["json"]["message"])


# name -> (renderer, marker that must come AFTER the also section, or None)
RENDERERS: dict[str, tuple[Callable[[AlertData], str], str | None]] = {
    "slack": (_render_webhook(_WEBHOOK_URLS["slack"]), "Links"),
    "mattermost": (_render_webhook(_WEBHOOK_URLS["mattermost"]), "Links"),
    "telegram": (_render_telegram, "Open dashboard"),
    "email": (_render_email_html, "Open dashboard"),
    "discord": (_render_discord, None),  # links ride in the description; the field follows it
    "teams": (_render_teams, "Action.OpenUrl"),
    "googlechat": (_render_googlechat, "buttonList"),
    "ntfy": (_render_ntfy, DASHBOARD),
}


@pytest.mark.parametrize("name", list(RENDERERS))
class TestNativeRendering:
    def test_ungrouped_is_identical_and_has_no_section(self, name: str) -> None:
        render, _ = RENDERERS[name]
        plain = _ungrouped()
        explicit = dataclasses.replace(plain, group=[], group_family=None)
        assert render(plain) == render(explicit)
        assert "Also alerting" not in render(plain)
        assert "Also recovered" not in render(plain)

    def test_grouped_anomaly_lists_members_before_links(self, name: str) -> None:
        render, after = RENDERERS[name]
        out = render(_grouped())
        assert "Also alerting" in out
        assert "purchases_provider_a (provider=a)" in out
        assert "purchases_provider_b (provider=b)" in out
        assert "Also recovered" not in out
        if after is not None:
            assert out.index("Also alerting") < out.index(after, out.index("Value"))

    def test_grouped_recovery_says_also_recovered(self, name: str) -> None:
        render, _ = RENDERERS[name]
        out = render(_grouped(recovery=True))
        assert "Also recovered" in out
        assert "Also alerting" not in out
        assert "purchases_provider_a" in out

    def test_section_appears_once(self, name: str) -> None:
        render, _ = RENDERERS[name]
        out = render(_grouped())
        assert out.count("Also alerting") == 1


class TestChannelSpecifics:
    def test_slack_title_uses_slack_bold_and_bullets(self) -> None:
        ch = WebhookChannel(webhook_url=_WEBHOOK_URLS["slack"])
        text = ch.build_payload(_grouped())["attachments"][0]["text"]
        assert "*Also alerting*\n• purchases_provider_a (provider=a) — " in text

    def test_mattermost_title_uses_commonmark_bold(self) -> None:
        ch = WebhookChannel(webhook_url=_WEBHOOK_URLS["mattermost"])
        text = ch.build_payload(_grouped())["attachments"][0]["text"]
        assert "**Also alerting**\n• purchases_provider_a (provider=a)" in text

    def test_telegram_escapes_member_names(self) -> None:
        lead = _grouped()
        lead.group[0].alert_data = dataclasses.replace(lead.group[0].alert_data)
        lead.group[0].label = "a<b>&c"
        out = _render_telegram(lead)
        assert "a&lt;b&gt;&amp;c" in out
        assert "a<b>" not in out

    def test_email_plain_text_has_section_exactly_once(self) -> None:
        ch = EmailChannel(smtp_host="h", smtp_port=587, from_email="a@x.io", to_emails=["t@x.io"])
        plain = ch.format_message(_grouped())
        assert plain.count("Also alerting") == 1
        with patch("detectkit.alerting.channels.email.smtplib.SMTP") as smtp:
            assert ch.send(_grouped())
        msg = email.message_from_string(smtp.return_value.sendmail.call_args[0][2])
        plain, html_part = (
            part.get_payload(decode=True).decode("utf-8") for part in msg.get_payload()
        )
        assert plain.count("Also alerting") == 1
        assert html_part.count("Also alerting") == 1

    def test_discord_field_is_full_width_before_tail_fields(self) -> None:
        ch = DiscordChannel(webhook_url="https://discord.com/api/webhooks/1/a")
        fields = ch._build_embed(_grouped())["fields"]
        names = [f["name"] for f in fields]
        assert names[0] == "Also alerting"
        assert names.index("Also alerting") < names.index("Quorum")
        assert fields[0]["inline"] is False
        assert fields[0]["value"].startswith("• purchases_provider_a (provider=a) — ")

    def test_discord_field_truncates_on_line_boundary(self) -> None:
        ch = DiscordChannel(webhook_url="https://discord.com/api/webhooks/1/a")
        lead = _grouped()
        lead.group = [
            GroupMember(_alert(f"purchases_provider_{i:03d}"), label="provider=x", deviation=0.1)
            for i in range(60)
        ]
        field = ch._build_embed(lead)["fields"][0]
        assert len(field["value"]) <= 1024
        assert field["value"].rsplit("\n", 1)[-1].startswith("… +")
        for line in field["value"].split("\n")[:-1]:
            assert line.startswith("• purchases_provider_")
            assert line.endswith("%") or "—" in line

    def test_teams_has_bold_title_and_factset(self) -> None:
        card = TeamsChannel(webhook_url="https://example.com/flow").build_card(_grouped())
        body = card["body"]
        idx = next(i for i, b in enumerate(body) if b.get("text") == "Also alerting")
        assert body[idx]["weight"] == "Bolder"
        facts = body[idx + 1]["facts"]
        assert [f["title"] for f in facts] == [
            "purchases_provider_a (provider=a)",
            "purchases_provider_b (provider=b)",
        ]
        assert "actions" in card

    def test_googlechat_section_header_and_widgets(self) -> None:
        card = GoogleChatChannel(webhook_url="https://chat.example.com/w").build_card(_grouped())
        sections = card["sections"]
        sec = next(s for s in sections if s.get("header") == "Also alerting")
        assert [w["decoratedText"]["topLabel"] for w in sec["widgets"]] == [
            "purchases_provider_a (provider=a)",
            "purchases_provider_b (provider=b)",
        ]
        assert sections.index(sec) < len(sections) - 1  # buttons come after
        assert "buttonList" in sections[-1]["widgets"][0]

    def test_ntfy_message_stays_within_byte_cap(self) -> None:
        lead = _grouped()
        lead.group = [
            GroupMember(_alert(f"purchases_provider_{i:03d}"), label="provider=x")
            for i in range(300)
        ]
        assert len(_render_ntfy(lead).encode("utf-8")) <= 3800


class TestJsonFormat:
    def test_group_object_with_members(self) -> None:
        ch = WebhookChannel(webhook_url="https://x.example.com/h", format="json")
        payload = ch.build_event_payload(_grouped())
        group = payload["group"]
        assert group["family"] == "purchases"
        assert group["title"] == "Also alerting"
        assert len(group["members"]) == 2
        m = group["members"][0]
        assert m["metric"] == "purchases_provider_a"
        assert m["label"] == "provider=a"
        assert m["kind"] == "anomaly"
        assert m["value"] == 40.0
        assert m["expected"] == {"lower": 70.0, "upper": 90.0}
        assert m["deviation"] == 0.35
        assert m["streak"] == 3
        assert m["onset"] == "2024-01-01T11:30:00Z"
        assert {"severity", "direction"} <= set(m)
        json.dumps(payload)  # serializable

    def test_group_key_absent_when_ungrouped(self) -> None:
        ch = WebhookChannel(webhook_url="https://x.example.com/h", format="json")
        assert "group" not in ch.build_event_payload(_ungrouped())

    def test_recovery_title(self) -> None:
        ch = WebhookChannel(webhook_url="https://x.example.com/h", format="json")
        payload = ch.build_event_payload(_grouped(recovery=True))
        assert payload["group"]["title"] == "Also recovered"
        assert payload["group"]["members"][0]["kind"] == "recovery"


class TestAlertmanagerFormat:
    def _ch(self) -> WebhookChannel:
        return WebhookChannel(webhook_url="https://x.example.com/h", format="alertmanager")

    def test_three_alerts_with_distinct_fingerprints(self) -> None:
        payload = self._ch().build_alertmanager_payload(_grouped())
        alerts = payload["alerts"]
        assert len(alerts) == 3
        assert len({a["fingerprint"] for a in alerts}) == 3
        assert alerts[0]["labels"]["metric"] == "purchases"
        assert payload["groupLabels"] == {"lineage_family": "purchases"}
        assert payload["groupKey"].endswith("/lineage/purchases")
        assert payload["status"] == "firing"
        # common maps are the intersection across alerts
        assert payload["commonLabels"] == {
            "kind": "anomaly",
            "source": "detectkit",
            "severity": "critical",
            "project": "demo",
        }
        assert "summary" not in payload["commonAnnotations"]

    def test_member_entries_equal_standalone_entries(self) -> None:
        ch = self._ch()
        lead = _grouped()
        payload = ch.build_alertmanager_payload(lead)
        for entry, member in zip(payload["alerts"][1:], lead.group):
            alone = ch.build_alertmanager_payload(member.alert_data)["alerts"][0]
            assert entry == alone

    def test_resolve_pairs_with_trigger(self) -> None:
        ch = self._ch()
        firing = ch.build_alertmanager_payload(_grouped())
        resolved = ch.build_alertmanager_payload(_grouped(recovery=True))
        assert resolved["status"] == "resolved"
        assert [a["fingerprint"] for a in firing["alerts"]] == [
            a["fingerprint"] for a in resolved["alerts"]
        ]
        assert all(a["status"] == "resolved" for a in resolved["alerts"])

    def test_ungrouped_unchanged(self) -> None:
        payload = self._ch().build_alertmanager_payload(_ungrouped())
        assert len(payload["alerts"]) == 1
        assert payload["groupLabels"] == {"alertname": "purchases"}
        assert payload["commonLabels"] == payload["alerts"][0]["labels"]
        assert payload["commonAnnotations"] == payload["alerts"][0]["annotations"]


class TestCustomTemplate:
    TEMPLATES = {
        "plain": "{metric_name} is at {value_display}",
        "with_lines": "{metric_name}\n{also_title}:\n{also_lines}",
        "with_block": "{metric_name}{also_block}",
    }

    @pytest.mark.parametrize(
        "channel",
        [
            WebhookChannel(webhook_url="https://x.example.com/h"),
            TelegramChannel(bot_token="t", chat_id="1"),
            NtfyChannel(topic="t"),
        ],
    )
    def test_appended_once_without_placeholder(self, channel: Any) -> None:
        msg = channel.format_message(_grouped(), self.TEMPLATES["plain"])
        assert msg.count("Also alerting") == 1
        assert "purchases_provider_a (provider=a)" in msg

    @pytest.mark.parametrize("key", ["with_lines", "with_block"])
    def test_not_doubled_when_template_places_it(self, key: str) -> None:
        ch = WebhookChannel(webhook_url="https://x.example.com/h")
        msg = ch.format_message(_grouped(), self.TEMPLATES[key])
        assert msg.count("Also alerting") == 1
        assert msg.count("purchases_provider_a") == 1

    def test_ungrouped_custom_template_unchanged(self) -> None:
        ch = WebhookChannel(webhook_url="https://x.example.com/h")
        assert ch.format_message(_ungrouped(), "{metric_name}") == "purchases"

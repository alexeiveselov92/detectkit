"""Alert grouping within one run (RFC 0002 phase 4a): the plan, the buffer, `dtk run`."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import yaml

from detectkit.alerting.channels.base import AlertData
from detectkit.alerting.grouping import (
    AlertGroupBuffer,
    MemberInfo,
    PendingAlert,
    deviation_of,
    plan_alert_groups,
)
from detectkit.config.metric_config import MetricConfig
from detectkit.config.project_config import ProjectCorrelationConfig
from detectkit.utils.datetime_utils import now_utc_naive


def _config(name: str, lineage: dict[str, Any] | None, **extra: Any) -> MetricConfig:
    body: dict[str, Any] = {
        "name": name,
        "interval": "1h",
        "query": "SELECT 1",
        "detectors": [{"type": "mad"}],
        **extra,
    }
    if lineage is not None:
        body["lineage"] = lineage
    return MetricConfig(**body)


# ── the plan ────────────────────────────────────────────────────────────────


def test_only_lineage_families_with_two_members_in_the_run_are_grouped() -> None:
    plan = plan_alert_groups(
        [
            _config("total", {"measure": "m"}),
            _config("a", {"measure": "m", "slice": {"p": "a"}}),
            _config("ab", {"measure": "m", "slice": {"p": "a", "r": "x"}}),
            _config("per_user", {"ratio": {"numerator": "m", "denominator": "users"}}),
            _config("alone", {"measure": "other"}),
            _config("plain", None),
            _config("opted_out", {"measure": "m", "slice": {"p": "b"}}, alert_grouping=False),
        ]
    )
    assert set(plan) == {"total", "a", "ab", "per_user"}
    assert plan["total"] == MemberInfo("m", "total", (0, 0))
    assert plan["a"] == MemberInfo("m", "p=a", (1, 1))
    assert plan["ab"] == MemberInfo("m", "p=a, r=x", (1, 2))
    assert plan["per_user"] == MemberInfo("m", "ratio", (2, 0))


def test_the_grouping_config_validates_its_durations() -> None:
    cfg = ProjectCorrelationConfig(alert_grouping={"window": "1h", "max_open": 3600})
    assert cfg.alert_grouping is not None and cfg.alert_grouping.window == "1h"
    assert ProjectCorrelationConfig().alert_grouping is None
    for bad in ({"window": "soon"}, {"max_open": 0}):
        with pytest.raises(ValueError):
            ProjectCorrelationConfig(alert_grouping=bad)
    assert _config("x", None).alert_grouping is True


# ── the buffer ──────────────────────────────────────────────────────────────


def _alert(name: str, value: float = 10.0, severity: float = 1.0, **kw: Any) -> AlertData:
    return AlertData(
        metric_name=name,
        timestamp=datetime(2026, 12, 1, 12),
        timezone="UTC",
        value=value,
        confidence_lower=kw.pop("lower", 90.0),
        confidence_upper=kw.pop("upper", 110.0),
        detector_name="MADDetector",
        detector_params="{}",
        direction="down",
        severity=severity,
        detection_metadata={},
        **kw,
    )


class _Channel:
    def __init__(self, name: str, sent: list[tuple[str, AlertData, Any]], ok: bool) -> None:
        self.name, self.sent, self.ok = name, sent, ok

    def send(self, data: AlertData, template: Any = None) -> bool:
        self.sent.append((self.name, data, template))
        return self.ok


class _Run:
    """A buffer over fake channels; records every send and every state stamp."""

    def __init__(self, members: dict[str, MemberInfo], failing: set[str] = frozenset()):
        self.sent: list[tuple[str, AlertData, Any]] = []
        self.stamped: list[str] = []
        self.buffer = AlertGroupBuffer(
            members,
            create_channels=lambda names: [_Channel(n, self.sent, n not in failing) for n in names],
        )

    def add(self, name: str, channels: list[str], data: AlertData | None = None, **kw: Any):
        info = self.buffer.info(name)
        assert info is not None
        self.buffer.add(
            PendingAlert(
                metric_name=name,
                kind=kw.pop("kind", "alert"),
                alert_data=data or _alert(name, **kw),
                template=f"tpl-{name}",
                channel_names=channels,
                info=info,
                mark_sent=lambda: self.stamped.append(name),
            )
        )


MEMBERS = {
    "total": MemberInfo("m", "total", (0, 0)),
    "a": MemberInfo("m", "p=a", (1, 1)),
    "b": MemberInfo("m", "p=b", (1, 1)),
    "ab": MemberInfo("m", "p=a, r=x", (1, 2)),
}


def test_one_message_per_family_and_channel_led_by_the_total() -> None:
    run = _Run(MEMBERS)
    run.add("b", ["hook", "team"], severity=9.0, mentions=["@b-owner"])
    run.add("total", ["hook"], mentions=["@oncall"])
    run.add("a", ["hook"], severity=5.0, mentions=["@oncall"])
    result = run.buffer.flush(echo=lambda _: None)

    by_channel = {ch: (data, tpl) for ch, data, tpl in run.sent}
    hook, hook_tpl = by_channel["hook"]
    assert hook.metric_name == "total" and hook_tpl == "tpl-total"
    assert [m.metric_name for m in hook.group] == ["b", "a"]  # severity order inside a rank
    assert [m.label for m in hook.group] == ["p=b", "p=a"]
    assert hook.group_family == "m"
    assert hook.mentions == ["@oncall", "@b-owner"]
    # b also goes to a channel the total doesn't reach: alone, unchanged
    team, team_tpl = by_channel["team"]
    assert team.metric_name == "b" and team.group == [] and team_tpl == "tpl-b"

    assert result.sent == {"total": 1, "b": 1} and result.folded == {"b": 1, "a": 1}
    assert sorted(run.stamped) == ["a", "b", "total"]
    assert [(g["channel"], g["lead"], g["members"], g["delivered"]) for g in result.groups] == [
        ("hook", "total", ["b", "a"], True),
        ("team", "b", [], True),
    ]


def test_without_the_total_the_shallowest_slice_leads() -> None:
    run = _Run(MEMBERS)
    run.add("ab", ["hook"], severity=50.0)
    run.add("b", ["hook"], severity=1.0)
    run.add("a", ["hook"], severity=1.0)
    run.buffer.flush(echo=lambda _: None)
    ((_, data, _),) = run.sent
    assert data.metric_name == "a"  # rank (1, 1) before (1, 2); ties by name
    assert [m.metric_name for m in data.group] == ["b", "ab"]


def test_a_group_of_one_is_the_members_own_alert_unchanged() -> None:
    run = _Run(MEMBERS)
    own = _alert("a")
    run.add("a", ["hook"], data=own)
    run.buffer.flush(echo=lambda _: None)
    assert run.sent == [("hook", own, "tpl-a")]  # the very object, no group


def test_a_failed_delivery_stamps_nothing_and_counts_nothing() -> None:
    run = _Run(MEMBERS, failing={"hook"})
    run.add("total", ["hook"])
    run.add("a", ["hook", "team"])
    result = run.buffer.flush(echo=lambda _: None)
    assert run.stamped == ["a"]  # delivered on team only
    assert result.sent == {"a": 1} and result.folded == {}
    assert [g["delivered"] for g in result.groups] == [False, True]


def test_several_blocks_of_one_metric_on_one_channel_appear_once() -> None:
    run = _Run(MEMBERS)
    run.add("total", ["hook"])
    run.add("a", ["hook"], severity=1.0)
    run.add("a", ["hook"], severity=7.0)
    run.buffer.flush(echo=lambda _: None)
    ((_, data, _),) = run.sent
    assert [m.alert_data.severity for m in data.group] == [7.0]
    assert run.stamped == ["total", "a", "a"]  # both blocks' state is stamped


def test_recoveries_group_apart_from_alerts_and_flush_is_idempotent() -> None:
    run = _Run(MEMBERS)
    run.add("total", ["hook"], kind="recovery", data=_alert("total", is_recovery=True))
    run.add("a", ["hook"], kind="recovery", data=_alert("a", is_recovery=True))
    run.add("b", ["hook"])
    result = run.buffer.flush(echo=lambda _: None)
    kinds = sorted((g["kind"], g["lead"], tuple(g["members"])) for g in result.groups)
    assert kinds == [("alert", "b", ()), ("recovery", "total", ("a",))]
    assert len(run.sent) == 2
    assert run.buffer.flush(echo=lambda _: None).groups == [] and len(run.sent) == 2


def test_deviation_is_relative_to_the_band_center() -> None:
    assert deviation_of(_alert("x", value=20.0)) == pytest.approx(-0.8)
    assert deviation_of(_alert("x", value=20.0, is_recovery=True)) is None
    assert deviation_of(_alert("x", lower=None)) is None
    assert deviation_of(_alert("x", lower=-1.0, upper=1.0)) is None


# ── `dtk run` end to end (DuckDB state, webhook posts captured) ────────────

duckdb = pytest.importorskip("duckdb")

SQL = (
    "SELECT ts AS timestamp, {value} AS value FROM generate_series("
    "TIMESTAMP '{{{{ dtk_start_time }}}}', TIMESTAMP '{{{{ dtk_end_time }}}}', "
    "INTERVAL '{{{{ interval_seconds }}}} seconds') t(ts) "
    "WHERE ts < TIMESTAMP '{{{{ dtk_end_time }}}}'"
)
METRICS = [  # name, value, slice, channels
    ("total", 1000, {}, ["hook"]),
    ("a", 880, {"p": "a"}, ["hook"]),
    ("b", 120, {"p": "b"}, ["hook", "team"]),
]


def _project(root: Path, *, grouping: bool, lineage: bool = True) -> Path:
    (root / "metrics").mkdir(parents=True)
    project: dict[str, Any] = {"name": "p", "default_profile": "local"}
    if grouping:
        project["correlation"] = {"alert_grouping": {}}
    (root / "detectkit_project.yml").write_text(yaml.safe_dump(project))
    (root / "profiles.yml").write_text(
        yaml.safe_dump(
            {
                "default_profile": "local",
                "profiles": {"local": {"type": "duckdb", "path": str(root / "s.duckdb")}},
                "alert_channels": {
                    "hook": {"type": "mattermost", "webhook_url": "http://hook.invalid/x"},
                    "team": {"type": "slack", "webhook_url": "http://team.invalid/x"},
                },
            }
        )
    )
    for name, value, slice_, channels in METRICS:
        body: dict[str, Any] = {
            "name": name,
            "interval": "1h",
            "loading_start_time": "2026-11-29 00:00:00",
            "query": SQL.format(value=value),
            # every point breaches: the alert fires on the latest one
            "detectors": [{"type": "manual_bounds", "params": {"upper_bound": value / 2}}],
            "alerting": {"channels": channels, "consecutive_anomalies": 1},
        }
        if lineage:
            body["lineage"] = {"measure": "m", "slice": slice_}
        (root / "metrics" / f"{name}.yml").write_text(yaml.safe_dump(body))
    return root


def _run(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], list]:
    from click.testing import CliRunner

    from detectkit.cli.main import cli

    posts: list[tuple[str, dict[str, Any]]] = []

    def fake_post(url: str, data: Any = None, **_: Any) -> Any:
        posts.append((url, json.loads(data)))
        return mock.Mock(raise_for_status=lambda: None)

    monkeypatch.chdir(root)
    try:
        runner = CliRunner(mix_stderr=False)  # click < 8.2 mixes stderr into stdout
    except TypeError:
        runner = CliRunner()
    with mock.patch("detectkit.alerting.channels.webhook.requests.post", fake_post):
        run = runner.invoke(cli, ["run", "--select", "*", "--json"])
    assert run.exit_code == 0, run.output
    return json.loads(run.stdout), posts


def _body(post: tuple[str, dict[str, Any]]) -> str:
    return post[1]["attachments"][0]["text"]


def test_dtk_run_folds_a_family_into_one_message_per_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary, posts = _run(_project(tmp_path, grouping=True), monkeypatch)

    assert sorted(url for url, _ in posts) == ["http://hook.invalid/x", "http://team.invalid/x"]
    hook = next(p for p in posts if p[0] == "http://hook.invalid/x")
    assert "total" in hook[1]["attachments"][0]["title"]
    # incident_id is random; phase 4b opens one incident per (family, channel)
    groups = [{k: v for k, v in g.items() if k != "incident_id"} for g in summary["alert_groups"]]
    assert all(g["incident_id"] for g in summary["alert_groups"])
    assert groups == [
        {
            "kind": "alert",
            "family": "m",
            "channel": "hook",
            "lead": "total",
            "members": ["a", "b"],
            "delivered": True,
            "incident": "opened",
        },
        {
            "kind": "alert",
            "family": "m",
            "channel": "team",
            "lead": "b",
            "members": [],
            "delivered": True,
            "incident": "opened",
        },
    ]
    rows = {m["name"]: (m["alerts_sent"], m["alerts_folded"]) for m in summary["metrics"]}
    assert rows == {"total": (1, 0), "a": (0, 1), "b": (1, 1)}
    assert summary["totals"]["alerts_sent"] == 2 and summary["totals"]["alerts_folded"] == 2

    # every member's state was stamped at flush, as if its own alert went out
    con = duckdb.connect(str(tmp_path / "s.duckdb"))  # same config as the run's connection
    try:
        rows = con.sql(
            "SELECT metric_name, alert_count FROM detectkit._dtk_alert_states ORDER BY 1"
        ).fetchall()
    finally:
        con.close()
    assert rows == [("a", 1), ("b", 1), ("total", 1)]


def test_without_grouping_or_lineage_every_alert_goes_out_alone_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hour = now_utc_naive().replace(minute=0, second=0, microsecond=0)
    off, off_posts = _run(_project(tmp_path / "off", grouping=False), monkeypatch)
    plain, plain_posts = _run(
        _project(tmp_path / "plain", grouping=True, lineage=False), monkeypatch
    )
    if now_utc_naive().replace(minute=0, second=0, microsecond=0) != hour:
        pytest.skip("the hour turned between the two runs; the bodies name the latest hour")

    assert len(off_posts) == 4  # total, a, b ×2: one message per metric and channel
    assert "alert_groups" not in off and "alerts_folded" not in off["totals"]
    assert all("alerts_folded" not in m for m in off["metrics"])
    # grouping on, but nothing declares lineage: byte-identical to grouping off
    assert plain_posts == off_posts
    assert "alert_groups" not in plain

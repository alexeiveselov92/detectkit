"""The run-level alert buffer: collect grouped alerts, flush one message per group.

RFC 0002 phase 4a. A grouped metric's alert step decides exactly as before, then
hands its fired alert (or recovery) here instead of sending it. After the last
metric, :meth:`AlertGroupBuffer.flush` sends **one message per (kind, family,
channel)**: the lead's own message plus an "Also alerting" / "Also recovered"
section naming the other members. A group of one is the member's own message,
unchanged.

State is written at flush, not at decision, and only for a member whose message was
delivered: each member's ``_dtk_alert_states`` is stamped exactly as if its own
alert had gone out, so cooldown and recovery keep working per metric, and a process
that dies before the flush leaves no stamp — the next run fires again.
"""

from __future__ import annotations

import dataclasses
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from detectkit.alerting.channels.base import AlertData, BaseAlertChannel, GroupMember
from detectkit.alerting.grouping.incidents import IncidentTracker
from detectkit.alerting.grouping.plan import MemberInfo

Kind = Literal["alert", "recovery"]


@dataclass
class PendingAlert:
    """One decided alert (or recovery) of one alerting block, waiting for the flush."""

    metric_name: str
    kind: Kind
    alert_data: AlertData
    template: str | None
    channel_names: list[str]
    info: MemberInfo
    mark_sent: Callable[[], None]  # stamps the block's state as after a delivery
    # The block's notify_on_recovery (phase 4b evaluates recoveries of grouped members
    # without it too, so the incident knows who is still anomalous).
    notify: bool = True

    @property
    def severity(self) -> float:
        sev = self.alert_data.severity
        return float(sev) if isinstance(sev, int | float) and math.isfinite(sev) else 0.0


@dataclass
class FlushResult:
    """What the flush delivered, per metric and per group."""

    sent: dict[str, int] = field(default_factory=dict)  # messages that went out as lead
    folded: dict[str, int] = field(default_factory=dict)  # carried in another's message
    groups: list[dict[str, Any]] = field(default_factory=list)
    incidents: list[dict[str, Any]] = field(default_factory=list)  # phase 4b events


def deviation_of(alert_data: AlertData) -> float | None:
    """``(value - band center) / |center|`` for an anomaly with both bounds known."""
    if alert_data.is_recovery:
        return None
    values = (alert_data.value, alert_data.confidence_lower, alert_data.confidence_upper)
    if not all(isinstance(v, int | float) and math.isfinite(v) for v in values):
        return None
    value, lower, upper = (float(v) for v in values)  # type: ignore[arg-type]
    center = (lower + upper) / 2
    if center == 0:
        return None
    return (value - center) / abs(center)


def _lead_key(p: PendingAlert) -> tuple[Any, ...]:
    return (p.info.rank, -p.severity, p.metric_name)


def rank_members(items: list[PendingAlert]) -> tuple[PendingAlert, list[PendingAlert]]:
    """The lead and the others, one entry per metric.

    Several blocks of one metric on one channel appear once, by the
    highest-severity alert.
    """
    best: dict[str, PendingAlert] = {}
    for p in sorted(items, key=_lead_key):
        best.setdefault(p.metric_name, p)
    ordered = sorted(best.values(), key=_lead_key)
    return ordered[0], ordered[1:]


def compose(
    lead: PendingAlert,
    others: list[PendingAlert],
    family: str,
    incident_note: str | None = None,
) -> AlertData:
    """The lead's message carrying *others* (unchanged for a group of one, no note)."""
    data = lead.alert_data
    if not others and incident_note is None:
        return data
    mentions = list(data.mentions)
    for o in others:
        mentions.extend(m for m in o.alert_data.mentions if m not in mentions)
    return dataclasses.replace(
        data,
        group=[
            GroupMember(
                alert_data=o.alert_data,
                label=o.info.label,
                deviation=deviation_of(o.alert_data),
            )
            for o in others
        ],
        group_family=family,
        mentions=mentions,
        incident_note=incident_note,
    )


class AlertGroupBuffer:
    """Collects the grouped metrics' alerts during a run; :meth:`flush` sends them."""

    def __init__(
        self,
        members: dict[str, MemberInfo],
        create_channels: Callable[[list[str]], list[BaseAlertChannel]],
        tracker: IncidentTracker | None = None,
    ) -> None:
        self.members = members
        self._create_channels = create_channels
        # Incident state across runs (phase 4b); ``None`` = within one run only (4a).
        self.tracker = tracker
        self._pending: list[PendingAlert] = []
        self.flushed = False

    def info(self, metric_name: str) -> MemberInfo | None:
        """The metric's family info when its alerts are grouped in this run."""
        return self.members.get(metric_name)

    def add(self, pending: PendingAlert) -> None:
        self._pending.append(pending)

    def __len__(self) -> int:
        return len(self._pending)

    def flush(self, echo: Callable[[str], None] = print) -> FlushResult:
        """Send every buffered alert, grouped; stamp the delivered members' state.

        Idempotent: a second call sends nothing.
        """
        result = FlushResult()
        if self.flushed:
            return result
        self.flushed = True
        pending, self._pending = self._pending, []
        if not pending:
            return result
        if self.tracker is not None:
            from detectkit.alerting.grouping._incident_flush import flush_with_incidents

            return flush_with_incidents(self, pending, result, echo)

        groups: dict[tuple[str, str, str], list[PendingAlert]] = defaultdict(list)
        for p in pending:
            for channel in dict.fromkeys(p.channel_names):
                groups[(p.kind, p.info.family, channel)].append(p)

        delivered: set[int] = set()
        echo("")
        echo("┌─ ALERT GROUPS")
        for (kind, family, channel), items in sorted(groups.items()):
            lead, others = rank_members(items)
            data = compose(lead, others, family)

            ok = self.send(channel, data, lead.template, kind, echo)
            if ok:
                delivered.update(id(p) for p in items)
                result.sent[lead.metric_name] = result.sent.get(lead.metric_name, 0) + 1
                for o in others:
                    result.folded[o.metric_name] = result.folded.get(o.metric_name, 0) + 1
            word = "recovery" if kind == "recovery" else "alert"
            folded = f" + {len(others)} folded" if others else ""
            mark = "✓" if ok else "✗"
            echo(f"│ {mark} {family} → {channel}: {word} led by {lead.metric_name}{folded}")
            result.groups.append(
                {
                    "kind": kind,
                    "family": family,
                    "channel": channel,
                    "lead": lead.metric_name,
                    "members": [o.metric_name for o in others],
                    "delivered": ok,
                }
            )

        for p in pending:
            if id(p) in delivered:
                p.mark_sent()
        echo(f"└─ {sum(1 for g in result.groups if g['delivered'])}/{len(result.groups)} delivered")
        return result

    def send(
        self,
        channel_name: str,
        data: AlertData,
        template: str | None,
        kind: Kind,
        echo: Callable[[str], None],
    ) -> bool:
        channels = self._create_channels([channel_name])
        if not channels:
            return False
        try:
            return bool(channels[0].send(data, template))
        except Exception as exc:  # one bad channel must not abort the flush
            echo(f"│ Error sending grouped {kind} via {channel_name}: {exc}")
            return False

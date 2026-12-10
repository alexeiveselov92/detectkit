"""The flush with incident state across runs (RFC 0002 phase 4b).

Per (family, channel), under the family lock:

- **alerts**: no live incident → the 4a message, and on delivery the incident opens;
  a live one (open, or resolved within ``window``) → one follow-up whose section
  title names the incident;
- **recoveries** of members of an open incident fold silently; when every member has
  recovered (and nobody fired this run) one incident recovery goes out if the lead's
  block set ``notify_on_recovery``; a failed delivery writes nothing, so the next run
  retries;
- other recoveries take the 4a path, and only blocks with ``notify_on_recovery`` send.

A member's ``_dtk_alert_states`` is stamped only when its alert or recovery was
delivered, or folded into an incident.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from detectkit.alerting.grouping.buffer import FlushResult, PendingAlert, compose, rank_members

if TYPE_CHECKING:
    from detectkit.alerting.grouping.buffer import AlertGroupBuffer


def flush_with_incidents(
    buffer: AlertGroupBuffer,
    pending: list[PendingAlert],
    result: FlushResult,
    echo: Callable[[str], None],
) -> FlushResult:
    tracker = buffer.tracker
    assert tracker is not None
    by_family: dict[str, dict[str, list[PendingAlert]]] = defaultdict(lambda: defaultdict(list))
    for p in pending:
        for channel in dict.fromkeys(p.channel_names):
            by_family[p.info.family][channel].append(p)

    stamped: set[int] = set()
    echo("")
    echo("┌─ ALERT GROUPS")
    for family in sorted(by_family):
        with tracker.lock(family, echo):
            for channel in sorted(by_family[family]):
                items = by_family[family][channel]
                _flush_channel(buffer, family, channel, items, result, stamped, echo)

    for p in pending:
        if id(p) in stamped:
            p.mark_sent()
    result.incidents = list(tracker.events)
    sent = sum(1 for g in result.groups if g["delivered"])
    echo(f"└─ {sent}/{len(result.groups)} delivered")
    return result


def _flush_channel(
    buffer: AlertGroupBuffer,
    family: str,
    channel: str,
    items: list[PendingAlert],
    result: FlushResult,
    stamped: set[int],
    echo: Callable[[str], None],
) -> None:
    tracker = buffer.tracker
    assert tracker is not None
    alerts = [p for p in items if p.kind == "alert"]
    recoveries = [p for p in items if p.kind == "recovery"]
    inc = tracker.current(family, channel)

    if alerts:
        lead, others = rank_members(alerts)
        note = tracker.follow_up_note(inc) if inc is not None else None
        ok = buffer.send(channel, compose(lead, others, family, note), lead.template, "alert", echo)
        members = {p.metric_name: _notify_of(alerts, p.metric_name) for p in alerts}
        if ok:
            if inc is None:
                inc = tracker.open(family, channel, lead.metric_name, members)
                event = "opened"
            else:
                tracker.join(inc, members)
                event = "follow_up"
            stamped.update(id(p) for p in alerts)
        else:
            event = "follow_up" if inc is not None else "opened"
        _record(result, "alert", family, channel, lead, others, ok, inc, event)
        _echo(echo, ok, family, channel, "alert", lead, others, event)

    if not recoveries:
        return
    live_open = inc is not None and inc["status"] == "open"
    in_inc = [p for p in recoveries if live_open and p.metric_name in inc["members"]]  # type: ignore[index]
    rest = [p for p in recoveries if p not in in_inc]

    if in_inc:
        assert inc is not None
        names = sorted({p.metric_name for p in in_inc})
        all_recovered = tracker.recover(inc, names)
        if all_recovered and not alerts:
            lead_entry = inc["members"].get(inc["lead_metric"], {})
            if lead_entry.get("notify_on_recovery", True):
                lead, others = _recovery_lead(in_inc, inc["lead_metric"])
                note = tracker.resolved_note(inc)
                data = compose(lead, others, family, note)
                ok = buffer.send(channel, data, lead.template, "recovery", echo)
                if ok:
                    tracker.resolve(inc, names)
                    stamped.update(id(p) for p in in_inc)
                _record(result, "recovery", family, channel, lead, others, ok, inc, "resolved")
                _echo(echo, ok, family, channel, "recovery", lead, others, "resolved")
            else:
                tracker.resolve(inc, names)
                stamped.update(id(p) for p in in_inc)
                echo(f"│ · {family} → {channel}: incident resolved (no recovery message)")
        else:
            tracker.save_member_recoveries(inc, names)
            stamped.update(id(p) for p in in_inc)
            echo(f"│ · {family} → {channel}: {', '.join(names)} recovered within the incident")

    notify_rest = [p for p in rest if p.notify]
    if notify_rest:
        lead, others = rank_members(notify_rest)
        ok = buffer.send(channel, compose(lead, others, family), lead.template, "recovery", echo)
        if ok:
            stamped.update(id(p) for p in notify_rest)
        _record(result, "recovery", family, channel, lead, others, ok, None, None)
        _echo(echo, ok, family, channel, "recovery", lead, others, None)


def _notify_of(items: list[PendingAlert], metric_name: str) -> bool:
    return any(p.notify for p in items if p.metric_name == metric_name)


def _recovery_lead(
    items: list[PendingAlert], incident_lead: str
) -> tuple[PendingAlert, list[PendingAlert]]:
    """The incident's lead when it recovers in this run, else the best-ranked."""
    lead, others = rank_members(items)
    if lead.metric_name != incident_lead:
        for i, o in enumerate(others):
            if o.metric_name == incident_lead:
                return o, [lead, *others[:i], *others[i + 1 :]]
    return lead, others


def _record(
    result: FlushResult,
    kind: str,
    family: str,
    channel: str,
    lead: PendingAlert,
    others: list[PendingAlert],
    ok: bool,
    inc: dict[str, Any] | None,
    event: str | None,
) -> None:
    if ok:
        result.sent[lead.metric_name] = result.sent.get(lead.metric_name, 0) + 1
        for o in others:
            result.folded[o.metric_name] = result.folded.get(o.metric_name, 0) + 1
    entry: dict[str, Any] = {
        "kind": kind,
        "family": family,
        "channel": channel,
        "lead": lead.metric_name,
        "members": [o.metric_name for o in others],
        "delivered": ok,
        "incident_id": inc["incident_id"] if inc is not None else None,
        "incident": event,
    }
    result.groups.append(entry)


def _echo(
    echo: Callable[[str], None],
    ok: bool,
    family: str,
    channel: str,
    kind: str,
    lead: PendingAlert,
    others: list[PendingAlert],
    event: str | None,
) -> None:
    word = "recovery" if kind == "recovery" else "alert"
    folded = f" + {len(others)} folded" if others else ""
    tag = {"opened": "", "follow_up": " (follow-up)", "resolved": " (incident resolved)"}
    mark = "✓" if ok else "✗"
    echo(
        f"│ {mark} {family} → {channel}: {word} led by {lead.metric_name}{folded}"
        f"{tag.get(event or '', '')}"
    )

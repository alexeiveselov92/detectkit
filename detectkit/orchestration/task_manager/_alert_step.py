"""ALERT pipeline step: evaluates conditions and dispatches notifications."""

from __future__ import annotations

import click

from detectkit.alerting.orchestrator import AlertConditions, AlertOrchestrator
from detectkit.alerting.scope import alert_detector_ids
from detectkit.config.metric_config import MetricConfig, parse_suppress_until
from detectkit.orchestration.task_manager._base import _TaskManagerBase
from detectkit.orchestration.task_manager._types import make_alert_config_id
from detectkit.utils.datetime_utils import now_utc_naive


def _with_web_link(links: dict[str, str], project_config: object, metric: str) -> dict[str, str]:
    """*links* plus "Open in detectkit" when the project sets ``web_url``.

    Unset ⇒ *links* unchanged, so messages stay byte-identical. A label the block
    already uses wins. Duck-typed: a stub project config without the method is fine.
    """
    from detectkit.alerting.channels.branding import WEB_LINK_LABEL  # noqa: PLC0415

    resolver = getattr(project_config, "metric_web_url", None)
    url = resolver(metric) if callable(resolver) else None
    if not url or WEB_LINK_LABEL in links:
        return links
    return {**links, WEB_LINK_LABEL: url}


class _AlertStepMixin(_TaskManagerBase):
    def _run_alert_step(self, config: MetricConfig) -> dict[str, int]:
        """Walk every active alert config and send/recover as needed."""
        alerts_sent = 0

        if not config.alerting:
            click.echo("  │ Alerting not enabled")
            return {"alerts_sent": 0}

        active_configs = [c for c in config.alerting if c.enabled and c.channels]
        if not active_configs:
            click.echo("  │ No active alert configs")
            return {"alerts_sent": 0}

        interval = config.get_interval()
        multi = len(active_configs) > 1
        # Same maturity cut-off as the load step: the no-data expectation (and
        # every other last-complete-point computation) must not run ahead of
        # what load has had a chance to persist under a loading_delay.
        loading_delay_seconds = self._loading_delay_seconds(config)
        # Same grid phase as the load step: the no-data check floors to the
        # metric's own interval grid (anchored on loading_start_time), not plain
        # epoch time, so a non-epoch-aligned start (e.g. :07 on a 10min grid)
        # doesn't make the exact-timestamp lookup ask for a boundary the loader
        # never writes — a permanent false no-data alert (issue #114).
        grid_phase_seconds = self._grid_phase_seconds(config)

        for i, alerting_config in enumerate(active_configs):
            if multi:
                click.echo(
                    f"  │ [config {i + 1}/{len(active_configs)}] "
                    f"channels: {alerting_config.channels}"
                )

            if alerting_config.suppress_until:
                suppress_dt = parse_suppress_until(alerting_config.suppress_until)
                if now_utc_naive() < suppress_dt:
                    click.echo(
                        f"  │ Alerts suppressed until " f"{alerting_config.suppress_until} UTC"
                    )
                    continue

            click.echo("  │ Checking alert conditions...")
            alert_config_id = make_alert_config_id(alerting_config)

            # Resolve the project-level "how to read this alert" link once per
            # alert config (brand default unless overridden / disabled). Duck-typed
            # so a stub project_config in tests without the resolver stays safe.
            help_resolver = getattr(self.project_config, "resolve_alert_help_url", None)
            help_url = help_resolver() if callable(help_resolver) else None

            conditions = AlertConditions.from_alert_config(alerting_config, interval.seconds)
            orchestrator = AlertOrchestrator(
                metric_name=config.name,
                interval=interval,
                alert_config_id=alert_config_id,
                conditions=conditions,
                timezone_display=alerting_config.timezone,
                internal=self.internal,
                alert_config=alerting_config,
                description=config.description,
                mentions=alerting_config.mentions,
                ai_synonyms=(config.ai_context.synonyms if config.ai_context else None),
                dashboard_url=alerting_config.dashboard_url,
                links=_with_web_link(alerting_config.links, self.project_config, config.name),
                project_name=getattr(self.project_config, "name", None),
                help_url=help_url,
                loading_delay_seconds=loading_delay_seconds,
                grid_phase_seconds=grid_phase_seconds,
                detector_ids=alert_detector_ids(config, alerting_config),
            )

            last_point = orchestrator.get_last_complete_point()

            # No-data branch must run BEFORE the recent_detections short-circuit
            # below: when data is missing there are no detections to evaluate,
            # so the regular path would silently exit with alerts_sent=0.
            should_no_data, no_data_alert_data = orchestrator.should_alert_no_data(last_point)
            if should_no_data:
                click.echo(
                    click.style(
                        f"  │ ⚠ No-data alert! Latest interval "
                        f"{last_point.strftime('%Y-%m-%d %H:%M:%S')} has no datapoint.",
                        fg="yellow",
                        bold=True,
                    )
                )
                alerts_sent += self._send_alerts(
                    orchestrator=orchestrator,
                    alerting_config=alerting_config,
                    alert_data=no_data_alert_data,
                    multi=multi,
                    template=alerting_config.template_no_data,
                )
                continue

            recent_detections = self._load_recent_detections(
                metric_name=config.name,
                last_point=last_point,
                # The wider of the two rules' windows (consecutive_anomalies
                # when the fraction rule isn't configured) — a too-narrow fetch
                # would silently starve the fraction rule.
                num_points=conditions.lookback_points,
            )

            if not recent_detections:
                click.echo("  │ No recent detections found")
                if not multi:
                    return {"alerts_sent": 0}
                continue

            should_alert, alert_data = orchestrator.should_alert(recent_detections)
            if should_alert:
                alerts_sent += self._send_alerts(
                    orchestrator=orchestrator,
                    alerting_config=alerting_config,
                    alert_data=alert_data,
                    multi=multi,
                )
                continue

            # With incident state (RFC 0002 phase 4b) a grouped member's recovery is
            # evaluated even without notify_on_recovery, so its incident knows who is
            # still anomalous; the flush decides what (if anything) is sent.
            if alerting_config.notify_on_recovery or self._tracks_incidents(config.name):
                self._maybe_send_recovery(
                    orchestrator=orchestrator,
                    alerting_config=alerting_config,
                    recent_detections=recent_detections,
                    multi=multi,
                )
            else:
                click.echo(f"  {'│' if multi else '└─'} No alert needed (conditions not met)")

        if multi:
            click.echo(f"  └─ Total alerts sent: {alerts_sent}")
        return {"alerts_sent": alerts_sent}

    # ── helpers ───────────────────────────────────────────────────────────

    def _send_alerts(
        self,
        *,
        orchestrator: AlertOrchestrator,
        alerting_config,
        alert_data,
        multi: bool,
        template=None,
    ) -> int:
        # No-data alerts log their own header above; only show the generic
        # "Alert triggered!" line for anomaly alerts.
        if not getattr(alert_data, "is_no_data", False):
            click.echo(
                click.style(
                    f"  │ ⚠ Alert triggered! "
                    f"Sending to {len(alerting_config.channels)} channel(s)...",
                    fg="yellow",
                    bold=True,
                )
            )

        if template is None and not getattr(alert_data, "is_no_data", False):
            # template_single covers single-point anomaly alerts,
            # template_consecutive covers streaks; each falls back to the
            # other when unset. No-data alerts keep template=None so the
            # channel's dedicated no-data default applies.
            consecutive_count = getattr(alert_data, "consecutive_count", 0) or 0
            if consecutive_count <= 1:
                template = alerting_config.template_single or alerting_config.template_consecutive
            else:
                template = alerting_config.template_consecutive or alerting_config.template_single

        if not getattr(alert_data, "is_no_data", False) and self._queue_for_grouping(
            orchestrator, alerting_config, alert_data, template, "alert", multi
        ):
            return 0

        channels = self._create_alert_channels(alerting_config.channels)
        if not channels:
            click.echo(
                click.style(
                    f"  {'│' if multi else '└─'} No valid alert channels available",
                    fg="yellow",
                )
            )
            return 0

        results = orchestrator.send_alerts(alert_data, channels, template=template)
        sent = sum(1 for ok in results.values() if ok)
        for channel_name, ok in results.items():
            mark = click.style("✓", fg="green") if ok else click.style("✗", fg="red")
            click.echo(f"  │   {mark} {channel_name}")

        click.echo(
            click.style(
                f"  {'│' if multi else '└─'} Sent {sent}/{len(channels)} alerts",
                fg="green" if sent > 0 else "yellow",
            )
        )
        return sent

    def _maybe_send_recovery(
        self,
        *,
        orchestrator: AlertOrchestrator,
        alerting_config,
        recent_detections,
        multi: bool,
    ) -> None:
        should_recover, recovery_data = orchestrator.should_send_recovery(recent_detections)
        if not should_recover:
            click.echo(f"  {'│' if multi else '└─'} No alert needed (conditions not met)")
            return

        click.echo(
            click.style(
                f"  │ ✓ Recovery detected! "
                f"Sending to {len(alerting_config.channels)} channel(s)...",
                fg="green",
                bold=True,
            )
        )

        if self._queue_for_grouping(
            orchestrator,
            alerting_config,
            recovery_data,
            alerting_config.template_recovery,
            "recovery",
            multi,
        ):
            return

        channels = self._create_alert_channels(alerting_config.channels)
        if not channels:
            click.echo(
                click.style(
                    f"  {'│' if multi else '└─'} No valid alert channels available",
                    fg="yellow",
                )
            )
            return

        results = orchestrator.send_recovery(
            recovery_data, channels, template=alerting_config.template_recovery
        )
        recovery_sent = sum(1 for ok in results.values() if ok)
        for channel_name, ok in results.items():
            mark = click.style("✓", fg="green") if ok else click.style("✗", fg="red")
            click.echo(f"  │   {mark} {channel_name}")

        click.echo(
            click.style(
                f"  {'│' if multi else '└─'} Sent {recovery_sent}/{len(channels)} "
                "recovery notifications",
                fg="green",
            )
        )

    def _tracks_incidents(self, metric_name: str) -> bool:
        """Whether this metric's alerts are grouped with incident state (phase 4b)."""
        buffer = self.alert_group_buffer
        return (
            buffer is not None
            and getattr(buffer, "tracker", None) is not None
            and buffer.info(metric_name) is not None
        )

    def _queue_for_grouping(
        self,
        orchestrator: AlertOrchestrator,
        alerting_config,
        alert_data,
        template,
        kind: str,
        multi: bool,
    ) -> bool:
        """Hand a grouped metric's decided alert to the run's buffer (RFC 0002 phase 4).

        Returns ``False`` — send now, exactly as without grouping — unless the run
        groups alerts and this metric is a member of a family with another metric
        in the run. State is stamped by the buffer's flush, after delivery.
        """
        buffer = self.alert_group_buffer
        info = buffer.info(orchestrator.metric_name) if buffer is not None else None
        if info is None:
            return False
        from detectkit.alerting.grouping import PendingAlert

        buffer.add(
            PendingAlert(
                metric_name=orchestrator.metric_name,
                kind="recovery" if kind == "recovery" else "alert",
                alert_data=alert_data,
                template=template,
                channel_names=list(alerting_config.channels),
                info=info,
                mark_sent=(
                    orchestrator.mark_recovery_sent
                    if kind == "recovery"
                    else orchestrator.mark_alert_sent
                ),
                notify=bool(alerting_config.notify_on_recovery),
            )
        )
        click.echo(
            f"  {'│' if multi else '└─'} Queued {kind} for grouping "
            f"(family {info.family}, {len(alerting_config.channels)} channel(s))"
        )
        return True

"""
Base alert channel interface.

All alert channels must inherit from BaseAlertChannel and implement
the send() method for delivering alerts to specific destinations.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from detectkit.alerting.channels.branding import ALERT_GUIDE_LABEL


@dataclass
class AlertData:
    """
    Data for alert message.

    Contains all information needed to format and send an alert.

    Attributes:
        metric_name: Name of the metric
        timestamp: Timestamp of the anomaly (datetime64)
        timezone: Timezone for display (e.g., "Europe/Moscow")
        value: Actual metric value (None for no-data alerts)
        confidence_lower: Lower confidence bound
        confidence_upper: Upper confidence bound
        detector_name: Name/ID of detector that found the anomaly
        detector_params: Detector parameters (JSON string)
        direction: Direction of anomaly ("above" or "below")
        severity: Severity score
        detection_metadata: Additional metadata from detector
        consecutive_count: Number of consecutive anomalies
        is_recovery: True for recovery notifications
        is_no_data: True for missing-data alerts (no_data_alert)
        project_name: Optional ``detectkit_project.yml`` name. Surfaces as
            ``{project_name}`` / ``{project_name_prefix}`` in templates and, by
            default, as a ``[name] `` prefix on every alert title/headline
            (anomaly, recovery, no-data, error) plus a brand-paired footer
            ("detectkit · name" on webhook/email). The detectkit pipeline stamps
            it from the project config; direct-API callers leave it ``None`` and
            render unchanged. Lets multiple projects share one alert channel —
            keeping the default brand bot name + avatar — without ambiguity.

    Alert-rule fields (``min_detectors``, ``direction_policy``,
    ``consecutive_required``, ``detector_count``) describe *why the alert
    fired* — the configured quorum/direction/consecutive thresholds plus
    the observed number of agreeing detectors. They are filled by the
    orchestrator from :class:`AlertConditions` and are deliberately kept
    distinct from the observed ``direction``/``consecutive_count`` above so
    templates can contrast "required vs actual". They default to ``None``
    so direct-API callers (and non-anomaly alerts) still render cleanly.
    """

    metric_name: str
    timestamp: Any  # datetime64 or datetime
    timezone: str
    value: float | None
    confidence_lower: float | None
    confidence_upper: float | None
    detector_name: str
    detector_params: str
    direction: str
    severity: float
    detection_metadata: dict[str, Any]
    consecutive_count: int = 1
    is_recovery: bool = False
    is_no_data: bool = False
    is_error: bool = False
    error_type: str | None = None
    error_message: str | None = None
    description: str | None = None
    mentions: list[str] = field(default_factory=list)
    # OSI-compatible AI grounding: the metric's alternative names. Exposed to
    # message templates as the OPT-IN ``{synonyms}`` / ``{synonyms_line}``
    # variables (via :meth:`build_context`) so a custom template can surface an
    # "Also known as: …" line — but the DEFAULT rendering deliberately does NOT
    # show it, so existing alerts are byte-identical. Stamped by the orchestrator
    # from ``MetricConfig.ai_context.synonyms``; defaults to empty.
    ai_synonyms: list[str] = field(default_factory=list)
    project_name: str | None = None
    # Optional actionable links surfaced in the message. ``dashboard_url`` is the
    # headline link (rendered natively as a clickable title/link on
    # Slack/Mattermost, an ``<a>`` on Telegram, a button in email, and exposed as
    # the ``{dashboard_url}`` template variable). ``links`` adds further
    # ``label -> url`` pairs for advanced use. Both default to empty so existing
    # callers and templates render unchanged.
    dashboard_url: str | None = None
    links: dict[str, str] = field(default_factory=dict)
    # "How to read this alert" link surfaced on every default-rendered message so
    # non-operator stakeholders can click through to a plain-language guide. The
    # orchestrator resolves it from ``ProjectConfig.alert_help_url`` (defaulting to
    # the official docs); direct-API callers leave it ``None`` and render unchanged.
    # Exposed to templates as ``{help_url}`` / ``{help_line}``.
    help_url: str | None = None
    # Alert rule (the parameters the alert fired with) — see class docstring.
    min_detectors: int | None = None
    direction_policy: str | None = None
    consecutive_required: int | None = None
    detector_count: int = 1
    # Incident timing — answers "how long has this been going on". The metric
    # ``interval_seconds`` lets the message express the streak in wall-clock
    # time; ``onset_timestamp`` is the first timestamp of the current anomalous
    # run (anomaly) / the just-ended incident (recovery); ``streak_capped`` is
    # True when the run is at least as long as the orchestrator's lookback
    # window, so the duration is rendered as a lower bound ("over …"). The
    # consecutive streak length itself rides on ``consecutive_count`` (the true
    # run length, resolved at fire time). All default to None/False so
    # direct-API callers and non-anomaly alerts render unchanged.
    interval_seconds: int | None = None
    onset_timestamp: Any | None = None
    streak_capped: bool = False
    # Fraction alert rule (``anomaly_window`` + ``min_anomaly_share``).
    # ``window_points`` / ``min_anomaly_share`` carry the CONFIGURED rule (set on
    # every alert of a share-configured config so the rule chip can name it);
    # ``window_matched`` + ``fired_by_share`` are set only when the fraction rule
    # (not the consecutive rule) actually fired, switching the lead sentence to
    # the window story. All default off, so existing alerts render byte-identical.
    window_points: int | None = None
    window_matched: int | None = None
    min_anomaly_share: float | None = None
    fired_by_share: bool = False
    # Data-maturity delay (``loading_delay``, resolved metric → project). Exposed
    # to message templates as the OPT-IN ``{data_delay_display}`` /
    # ``{data_delay_line}`` variables only — the default rendering deliberately
    # does NOT show it, so existing alerts stay byte-identical. Lets a custom
    # template disclose that every timestamp in the message deliberately trails
    # wall-clock by the configured delay. ``None``/0 renders unchanged.
    loading_delay_seconds: int | None = None
    # Alert grouping (RFC 0002 phase 4, opt-in via correlation.alert_grouping): the
    # other members of this metric's lineage family carried in the same message.
    # Empty by default, and every renderer draws the "Also alerting" / "Also
    # recovered" section only when it is set, so an ungrouped alert is unchanged.
    group: "list[GroupMember]" = field(default_factory=list)
    group_family: str | None = None
    # Incident state across runs (RFC 0002 phase 4b): the line naming the incident
    # this message follows up or resolves. It replaces the group section's title,
    # and the section is drawn when it is set even with no other member. Unset by
    # default, so nothing renders differently without incident state.
    incident_note: str | None = None

    @property
    def has_group_section(self) -> bool:
        """Whether renderers draw the "Also alerting" / incident section."""
        return bool(self.group) or bool(self.incident_note)


@dataclass
class GroupMember:
    """Another member of a lineage family, carried in the lead's message (RFC 0002 phase 4).

    ``alert_data`` is the member's own alert (or recovery), exactly as it would have
    been sent alone; ``label`` names its slice (``"provider=a"``, empty for a total or
    a ratio); ``deviation`` is ``(value - band center) / |center|`` when both bounds
    are known.
    """

    alert_data: AlertData
    label: str = ""
    deviation: float | None = None

    @property
    def metric_name(self) -> str:
        return self.alert_data.metric_name


def format_deviation(deviation: float | None) -> str:
    """``+12%`` / ``-80%`` (one decimal under 10 %), or ``""`` when unknown."""
    import math

    if deviation is None or not math.isfinite(deviation):
        return ""
    pct = deviation * 100
    return f"{pct:+.1f}%" if abs(pct) < 10 else f"{pct:+.0f}%"


def format_rule_display(
    *,
    min_detectors: Any,
    direction_policy: Any,
    consecutive_required: Any,
    window_points: int | None = None,
    min_anomaly_share: float | None = None,
    fired_by_share: bool = False,
    interval_seconds: int | None = None,
) -> str:
    """The alert-rule chip content, shared by every rendering surface.

    Legacy configs (no fraction rule) render the exact historical chip —
    ``min_detectors=… · direction=… · consecutive=…`` — byte-identical. A
    share-configured config names both OR-ed rules; a share-FIRED alert leads
    with the share rule (the one that actually tripped).
    """
    from detectkit.utils.datetime_utils import format_duration

    base = f"min_detectors={min_detectors} · direction={direction_policy}"
    if window_points and min_anomaly_share is not None:
        pct = f"{min_anomaly_share * 100:g}%"
        if interval_seconds:
            span = format_duration(window_points * interval_seconds)
        else:
            span = f"{window_points} points"
        share_rule = f"share>={pct} over {span}"
        if fired_by_share:
            return f"{base} · {share_rule}"
        return f"{base} · consecutive={consecutive_required} (or {share_rule})"
    return f"{base} · consecutive={consecutive_required}"


class BaseAlertChannel(ABC):
    """
    Abstract base class for alert channels.

    Alert channels deliver notifications to external systems when
    anomalies are detected. Each channel implements a specific
    delivery mechanism (webhook, email, etc.).

    Example:
        >>> class MyChannel(BaseAlertChannel):
        ...     def send(self, alert_data, template=None):
        ...         message = self.format_message(alert_data, template)
        ...         # Send via specific mechanism
        ...         return True
    """

    @abstractmethod
    def send(
        self,
        alert_data: AlertData,
        template: str | None = None,
    ) -> bool:
        """
        Send alert to this channel.

        Args:
            alert_data: Alert data to send
            template: Optional custom message template
                     Uses default template if None

        Returns:
            True if sent successfully, False otherwise

        Raises:
            Exception: If sending fails critically

        Example:
            >>> alert = AlertData(
            ...     metric_name="cpu_usage",
            ...     timestamp=datetime.now(),
            ...     value=95.0,
            ...     ...
            ... )
            >>> success = channel.send(alert)
        """
        pass

    def format_message(
        self,
        alert_data: AlertData,
        template: str | None = None,
        recovery_template: str | None = None,
    ) -> str:
        """
        Format alert message from template.

        Uses default template if none provided. Template variables:
        - {metric_name}
        - {timestamp}
        - {timezone}
        - {value} / {value_display}
        - {confidence_lower}
        - {confidence_upper}
        - {confidence_interval} — "[lower, upper]" or "N/A"
        - {expected_range} — one-sided aware: ">= lo", "<= hi",
          "[lo, hi]" or "N/A" (renders one-sided detector bounds cleanly)
        - {detector_name}
        - {detector_count} — observed detectors that agreed (the quorum)
        - {direction} — observed/locked direction of the anomaly
        - {direction_policy} — configured direction rule ("same"/"any"/...)
        - {min_detectors} — configured quorum threshold (the rule)
        - {consecutive_count} — true consecutive streak length (resolved at
          fire time, not capped at the rule's threshold)
        - {consecutive_required} — configured consecutive threshold (rule)
        - {rule_display} — the full alert-rule chip content (consecutive
          and/or the fraction rule, whichever is configured/fired)
        - {window_points} / {window_matched} — fraction-rule window size and
          matched count (empty when the fraction rule isn't configured/fired)
        - {interval_display} — metric interval as a string (e.g. "10min")
        - {duration_display} — how long the streak/incident lasted
          (e.g. "2h 30m"; "over …" when it predates the lookback window)
        - {onset_display} / {started_display} — first anomalous timestamp of
          the run ({started_display} adds "or earlier" when the run is capped)
        - {fired_display} — on-grid moment the alert first fired
          (onset + (consecutive_required − 1) × interval); empty when the run
          is capped or timing isn't wired in
        - {anomaly_lead} / {recovery_lead} — the ready-made plain-language
          lead sentence ("Anomalous for …" / "… Incident lasted …")
        - {window_line} — "Anomaly began: … | Latest reading: …" (anomaly) /
          "Anomaly began: … | Alert fired: … | Recovered: …" (recovery), or a
          single "Detected at: …" line when the onset is unknown
        - {severity}
        - {status}

        Args:
            alert_data: Alert data to format
            template: Optional custom template string

        Returns:
            Formatted message string

        Example:
            >>> template = "Anomaly in {metric_name}: {value}"
            >>> message = channel.format_message(alert_data, template)
        """
        if template is None:
            if alert_data.is_error:
                template = self.get_default_error_template()
            elif alert_data.is_no_data:
                template = self.get_default_no_data_template()
            elif alert_data.is_recovery:
                template = recovery_template or self.get_default_recovery_template()
            else:
                template = self.get_default_template()

        ctx = self.build_context(alert_data)

        try:
            message = template.format(**ctx)
        except (KeyError, ValueError, TypeError):
            # Template has an unknown variable or a format spec that doesn't fit
            # the actual value (e.g. ``{value:.2f}`` in a no-data template where
            # value is a string). Fall back to the kind-appropriate default.
            if alert_data.is_error:
                fallback = self.get_default_error_template()
            elif alert_data.is_no_data:
                fallback = self.get_default_no_data_template()
            elif alert_data.is_recovery:
                fallback = self.get_default_recovery_template()
            else:
                fallback = self.get_default_template()
            if template == fallback:
                # Already on the default — re-raise instead of recursing.
                raise
            # The fallback call already placed the group section; don't add it twice.
            return self.format_message(alert_data, fallback)

        # Alert grouping: a template that doesn't place the members itself gets the
        # "Also alerting" section appended, so a folded member is never invisible.
        if (
            alert_data.has_group_section
            and "{also_lines}" not in template
            and "{also_block}" not in template
        ):
            message = message + ctx["also_block"]
        return message

    def build_context(self, alert_data: AlertData) -> dict[str, Any]:
        """Compute the display-ready variables for *alert_data*.

        This is the **single source** of the values injected into message
        templates *and* consumed by channels that render natively (the webhook
        attachment fields, the Telegram HTML message, the email HTML card), so
        every surface stays consistent. It does no escaping — each channel
        applies its own (HTML for Telegram/email, markdown for webhook).

        Returns a dict whose keys are exactly the ``{placeholders}`` the default
        templates use, plus a few extras (``dashboard_url``, ``dashboard_line``).
        """
        import math
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        import numpy as np

        def _fmt_ts(value: Any) -> str:
            """Format a timestamp the same way for the main point and the onset:
            naive UTC → target timezone, with a ``(tz)`` suffix when set."""
            if value is None:
                return ""
            t = value
            if isinstance(t, np.datetime64):
                t = t.astype("datetime64[ms]").astype(datetime)
            if not isinstance(t, datetime):
                return str(t)
            if alert_data.timezone:
                t = t.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(alert_data.timezone))
                return f"{t.strftime('%Y-%m-%d %H:%M:%S')} ({alert_data.timezone})"
            return t.strftime("%Y-%m-%d %H:%M:%S")

        def _shift_ts(value: Any, seconds: int) -> Any:
            """Shift a timestamp forward by *seconds*, preserving its type."""
            if isinstance(value, np.datetime64):
                return value + np.timedelta64(int(seconds), "s")
            if isinstance(value, datetime):
                return value + timedelta(seconds=int(seconds))
            return value

        ts_str = _fmt_ts(alert_data.timestamp)
        onset_str = _fmt_ts(alert_data.onset_timestamp)

        # Format confidence interval
        if alert_data.confidence_lower is not None and alert_data.confidence_upper is not None:
            confidence_str = (
                f"[{alert_data.confidence_lower:.2f}, {alert_data.confidence_upper:.2f}]"
            )
        else:
            confidence_str = "N/A"

        # One-sided-aware expected range. A NaN/inf bound means "no bound on
        # that side" (e.g. ManualBounds with only ``lower_bound`` set), so we
        # render ">= lo" / "<= hi" instead of the confusing "[7.00, nan]".
        def _bounded(b: Any) -> bool:
            return b is not None and not (isinstance(b, float) and (math.isnan(b) or math.isinf(b)))

        lo_ok = _bounded(alert_data.confidence_lower)
        hi_ok = _bounded(alert_data.confidence_upper)
        if lo_ok and hi_ok:
            expected_range = (
                f"[{alert_data.confidence_lower:.2f}, {alert_data.confidence_upper:.2f}]"
            )
        elif lo_ok:
            expected_range = f">= {alert_data.confidence_lower:.2f}"
        elif hi_ok:
            expected_range = f"<= {alert_data.confidence_upper:.2f}"
        else:
            expected_range = "N/A"

        # Alert-rule display values. The orchestrator fills these from the
        # configured AlertConditions; for direct-API/non-anomaly callers that
        # leave them unset we fall back to the observed counts so the default
        # templates never render a bare "None".
        detector_count = alert_data.detector_count
        min_detectors = (
            alert_data.min_detectors if alert_data.min_detectors is not None else detector_count
        )
        consecutive_required = (
            alert_data.consecutive_required
            if alert_data.consecutive_required is not None
            else alert_data.consecutive_count
        )
        direction_policy = alert_data.direction_policy or alert_data.direction

        # Incident timing — the "how long has this been going on" story shared by
        # every channel. ``consecutive_count`` carries the *true* streak length
        # (resolved at fire time); together with the metric interval it becomes a
        # wall-clock duration and a plain-language lead. ``streak_capped`` means
        # the run is at least as long as the orchestrator's lookback window, so
        # the duration/started values render as lower bounds. Degrades cleanly to
        # the legacy "Latest X/Y consecutive points met the quorum." lead when no
        # interval is wired in (direct-API callers).
        from detectkit.core.interval import Interval
        from detectkit.utils.datetime_utils import format_duration

        interval_seconds = alert_data.interval_seconds
        streak = alert_data.consecutive_count or 0
        capped = alert_data.streak_capped
        interval_display = str(Interval(interval_seconds)) if interval_seconds else ""

        if (
            alert_data.fired_by_share
            and alert_data.window_points
            and alert_data.window_matched is not None
        ):
            # Fraction-rule story: a share alert has scattered matches, not a
            # contiguous streak, so the lead reports the window share instead
            # of a consecutive-run duration.
            window = alert_data.window_points
            matched = alert_data.window_matched
            observed_pct = f"{matched / window * 100:.0f}%"
            threshold_pct = (
                f"{alert_data.min_anomaly_share * 100:g}%"
                if alert_data.min_anomaly_share is not None
                else ""
            )
            streak_display = f"{matched}/{window}"
            started_display = onset_str
            if interval_seconds:
                duration_display = format_duration(window * interval_seconds)
                anomaly_lead = (
                    f"{matched} of the last {window} {interval_display} intervals were "
                    f"anomalous ({observed_pct}) — at or above the {threshold_pct} share "
                    f"threshold over {duration_display}."
                )
            else:
                duration_display = ""
                anomaly_lead = (
                    f"{matched} of the last {window} intervals were anomalous "
                    f"({observed_pct}) — at or above the {threshold_pct} share threshold."
                )
            recovery_lead = (
                "The alert condition no longer holds — the metric is back within "
                "expected bounds."
            )
        elif interval_seconds and streak >= 1:
            duration_display = format_duration(streak * interval_seconds)
            if capped:
                duration_display = f"over {duration_display}"
            streak_display = f"{streak}+" if capped else f"{streak}"
            started_display = f"{onset_str} or earlier" if (capped and onset_str) else onset_str
            intervals_word = "interval" if streak == 1 else "intervals"
            anomaly_lead = (
                f"Anomalous for {duration_display} — "
                f"{streak_display} consecutive {interval_display} {intervals_word}."
            )
            recovery_lead = (
                "The alert condition no longer holds — the metric is back within "
                f"expected bounds. Incident lasted {duration_display} "
                f"({streak_display} consecutive {interval_display} {intervals_word})."
            )
        else:
            duration_display = ""
            streak_display = f"{streak}" if streak else ""
            started_display = onset_str
            anomaly_lead = (
                f"Latest {alert_data.consecutive_count}/{consecutive_required} "
                "consecutive points met the quorum."
            )
            recovery_lead = (
                "The alert condition no longer holds — the metric is back within "
                "expected bounds."
            )

        # "Alert fired" — the on-grid moment the rule's consecutive threshold was
        # first met: onset + (consecutive_required - 1) * interval. Recovery
        # messages render it as the middle of the "anomaly began → alert fired →
        # recovered" timeline so a stakeholder can tell the onset apart from the
        # moment the rule tripped. It is a data-grid instant, not a dispatch
        # timestamp: with a ``loading_delay`` (and run cadence) the actual
        # notification goes out later. Skipped when the run is capped (onset is
        # only a lower bound, so the fire time is unknown) or timing isn't wired
        # in (direct-API callers). The firing message doesn't show it: there it
        # coincides with the latest point the alert is firing on.
        fired_display = ""
        if (
            alert_data.onset_timestamp is not None
            and interval_seconds
            and not capped
            # A share-fired alert's onset is the first matched point in the
            # window; onset + consecutive math doesn't describe its fire time.
            and not alert_data.fired_by_share
        ):
            req = (
                consecutive_required if (consecutive_required and consecutive_required >= 1) else 1
            )
            fired_ts = _shift_ts(alert_data.onset_timestamp, (req - 1) * interval_seconds)
            fired_display = _fmt_ts(fired_ts)

        # Kind-aware "window" line for the plain-text templates: the anomalous
        # span (began → latest, or began → fired → recovered) when known, else
        # the single point.
        kind = self.status_kind(alert_data)
        if started_display and kind == "anomaly":
            window_line = f"Anomaly began: {started_display} | Latest reading: {ts_str}\n"
        elif started_display and kind == "recovery":
            fired_part = f"Alert fired: {fired_display} | " if fired_display else ""
            window_line = f"Anomaly began: {started_display} | {fired_part}Recovered: {ts_str}\n"
        else:
            window_label = {
                "recovery": "Cleared at",
                "no_data": "Expected at",
                "error": "Detected at",
            }.get(kind, "Detected at")
            window_line = f"{window_label}: {ts_str}\n"

        # Display-safe value: stays usable even when value is None/NaN (no-data).
        raw_value = alert_data.value
        if raw_value is None or (isinstance(raw_value, float) and math.isnan(raw_value)):
            value_display = "no data"
            value_for_template: Any = "no data"
        else:
            value_display = f"{raw_value}"
            value_for_template = raw_value

        # Format description line (empty string if no description)
        description_line = f"{alert_data.description}\n" if alert_data.description else ""

        # OSI ai_context synonyms — the metric's alternative names. Provided as
        # OPT-IN template variables only (``{synonyms}`` / ``{synonyms_line}``);
        # the default templates do NOT reference them, so a metric without
        # ai_context — and every existing alert — renders unchanged. A custom
        # template can drop ``{synonyms_line}`` in to show "Also known as: …".
        synonyms = ", ".join(alert_data.ai_synonyms) if alert_data.ai_synonyms else ""
        synonyms_line = f"Also known as: {synonyms}\n" if synonyms else ""

        # Data-maturity delay (``loading_delay``) — OPT-IN template variables
        # only (``{data_delay_display}`` / ``{data_delay_line}``), same contract
        # as ``{synonyms_line}``: the default templates never reference them, so
        # every existing alert renders byte-identical. A custom template can
        # disclose that the message's timestamps deliberately trail wall-clock.
        delay_seconds = alert_data.loading_delay_seconds or 0
        data_delay_display = format_duration(delay_seconds) if delay_seconds else ""
        data_delay_line = (
            f"Data maturity delay: {data_delay_display} "
            "(timestamps intentionally trail real time)\n"
            if delay_seconds
            else ""
        )

        # Format mentions
        mentions_str = self.format_mentions(alert_data.mentions)
        mentions_line = f"\n{mentions_str}" if mentions_str else ""

        # Optional dashboard link surfaced both as a raw placeholder and a ready
        # "Dashboard: <url>" line (empty when unset so templates stay clean).
        dashboard_url = alert_data.dashboard_url or ""
        dashboard_line = f"Dashboard: {dashboard_url}\n" if dashboard_url else ""

        # "How to read this alert" link (same shape as dashboard): a raw
        # placeholder plus a ready-to-drop line, both empty when unset.
        help_url = alert_data.help_url or ""
        help_line = f"{ALERT_GUIDE_LABEL}: {help_url}\n" if help_url else ""

        # Project name + synth prefix for templates. Prefix is empty when
        # project_name is None so default templates render cleanly for
        # callers that don't set it.
        project_name = alert_data.project_name or ""
        project_name_prefix = f"[{alert_data.project_name}] " if alert_data.project_name else ""

        # Alert-rule chip content — the single shared string every surface
        # renders (default templates, webhook attachment, Telegram HTML, email).
        # Built from the SAME fallback-resolved values as the individual keys,
        # so legacy configs render the historical chip byte-identically.
        rule_display = format_rule_display(
            min_detectors=min_detectors,
            direction_policy=direction_policy,
            consecutive_required=consecutive_required,
            window_points=alert_data.window_points,
            min_anomaly_share=alert_data.min_anomaly_share,
            fired_by_share=alert_data.fired_by_share,
            interval_seconds=interval_seconds,
        )

        # Status keyword
        if alert_data.is_error:
            status = "ERROR"
        elif alert_data.is_no_data:
            status = "NO_DATA"
        elif alert_data.is_recovery:
            status = "RECOVERED"
        else:
            status = "ANOMALY"

        return {
            "metric_name": alert_data.metric_name,
            "project_name": project_name,
            "project_name_prefix": project_name_prefix,
            "timestamp": ts_str,
            "timezone": alert_data.timezone,
            "value": value_for_template,
            "value_display": value_display,
            "confidence_lower": alert_data.confidence_lower,
            "confidence_upper": alert_data.confidence_upper,
            "confidence_interval": confidence_str,
            "expected_range": expected_range,
            "detector_name": alert_data.detector_name,
            "detector_count": detector_count,
            "detector_params": alert_data.detector_params,
            "direction": alert_data.direction,
            "direction_policy": direction_policy,
            "min_detectors": min_detectors,
            "severity": alert_data.severity,
            "consecutive_count": alert_data.consecutive_count,
            "consecutive_required": consecutive_required,
            "rule_display": rule_display,
            "window_points": alert_data.window_points or "",
            "window_matched": alert_data.window_matched or "",
            "interval_display": interval_display,
            "duration_display": duration_display,
            "streak_display": streak_display,
            "streak_capped": capped,
            "onset_display": onset_str,
            "started_display": started_display,
            "fired_display": fired_display,
            "anomaly_lead": anomaly_lead,
            "recovery_lead": recovery_lead,
            "window_line": window_line,
            "status": status,
            "error_type": alert_data.error_type or "",
            "error_message": alert_data.error_message or "",
            "description": alert_data.description or "",
            "description_line": description_line,
            "synonyms": synonyms,
            "synonyms_line": synonyms_line,
            "data_delay_display": data_delay_display,
            "data_delay_line": data_delay_line,
            "dashboard_url": dashboard_url,
            "dashboard_line": dashboard_line,
            "help_url": help_url,
            "help_line": help_line,
            "help_label": ALERT_GUIDE_LABEL,
            "mentions": mentions_str,
            "mentions_line": mentions_line,
            **self._group_context(alert_data),
        }

    # ---- Alert grouping (RFC 0002 phase 4) ----

    def group_rows(self, alert_data: AlertData) -> list[tuple[str, str]]:
        """One ``(name, detail)`` pair per other family member carried in this message.

        *name* is ``metric (slice)``; *detail* is ``value · deviation · duration``
        with unknown parts left out. Plain text: each channel escapes and lays
        these out its own way (a line, a fact, a field).
        """
        rows: list[tuple[str, str]] = []
        for member in alert_data.group:
            m = member.alert_data
            ctx = self.build_context(m)
            name = member.metric_name + (f" ({member.label})" if member.label else "")
            parts = [str(ctx["value_display"])]
            dev = format_deviation(member.deviation)
            if dev:
                parts.append(dev)
            duration = str(ctx["duration_display"] or "")
            if duration:
                parts.append(f"lasted {duration}" if m.is_recovery else duration)
            rows.append((name, " · ".join(p for p in parts if p)))
        return rows

    def group_lines(self, alert_data: AlertData) -> list[str]:
        """``metric (slice) — value · deviation · duration``, one per member."""
        return [f"{name} — {detail}" for name, detail in self.group_rows(alert_data)]

    def group_title(self, alert_data: AlertData) -> str:
        """``Also alerting`` / ``Also recovered``, or the incident note (empty without either)."""
        if alert_data.incident_note:
            return alert_data.incident_note
        if not alert_data.group:
            return ""
        return "Also recovered" if alert_data.is_recovery else "Also alerting"

    def _group_context(self, alert_data: AlertData) -> dict[str, Any]:
        lines = self.group_lines(alert_data) if alert_data.group else []
        title = self.group_title(alert_data)
        also_lines = "\n".join(f"• {line}" for line in lines)
        return {
            "also_title": title,
            "also_lines": also_lines,
            "also_count": len(lines),
            "also_block": (
                f"\n\n{title}:\n{also_lines}" if lines else (f"\n\n{title}" if title else "")
            ),
            "group_family": alert_data.group_family or "",
        }

    # ---- Status presentation (shared accents across all channels) ----
    # Kept in sync with the brand status tokens (.claude/rules/design.md) and the
    # website status colors so chat, email and dashboards read the same way.
    _STATUS_COLORS = {
        "anomaly": "#D63232",
        "recovery": "#36A64F",
        "no_data": "#F0AD4E",
        "error": "#5A7A8C",
    }
    _STATUS_WORDS = {
        "anomaly": "Anomaly",
        "recovery": "Recovered",
        "no_data": "No data",
        "error": "Pipeline error",
    }
    # Colored status dots — the at-a-glance status cue that leads every alert
    # title/headline (and the only color cue on Telegram, which has no bar).
    _STATUS_EMOJI = {
        "anomaly": "\U0001f534",  # red circle
        "recovery": "\U0001f7e2",  # green circle
        "no_data": "\U0001f7e1",  # yellow circle
        "error": "\U0001f535",  # blue circle
    }

    @staticmethod
    def status_kind(alert_data: AlertData) -> str:
        """Return the alert kind: ``anomaly`` / ``recovery`` / ``no_data`` / ``error``."""
        if alert_data.is_error:
            return "error"
        if alert_data.is_no_data:
            return "no_data"
        if alert_data.is_recovery:
            return "recovery"
        return "anomaly"

    def status_color(self, alert_data: AlertData) -> str:
        """Accent color for this alert kind (hex)."""
        return self._STATUS_COLORS[self.status_kind(alert_data)]

    def status_word(self, alert_data: AlertData) -> str:
        """Human-readable status word for this alert kind."""
        return self._STATUS_WORDS[self.status_kind(alert_data)]

    def status_emoji(self, alert_data: AlertData) -> str:
        """Colored status dot for channels without a native color bar."""
        return self._STATUS_EMOJI[self.status_kind(alert_data)]

    def format_mentions(self, mentions: list[str]) -> str:
        """
        Format mentions list into platform-native syntax.

        Override in subclasses for platform-specific formatting.
        Default implementation prepends @ to each mention.

        Args:
            mentions: List of usernames or special keywords
                      ("channel", "all", "here")

        Returns:
            Formatted mentions string (e.g., "@john @here")
        """
        if not mentions:
            return ""
        return " ".join(f"@{m}" for m in mentions)

    def format_title(
        self,
        alert_data: AlertData,
    ) -> str:
        """
        Format alert title from template.

        Used by channels that support separate title fields (e.g., webhook attachments).

        Args:
            alert_data: Alert data to format

        Returns:
            Formatted title string
        """
        if alert_data.is_error:
            title_template = self.get_default_error_title_template()
        elif alert_data.is_no_data:
            title_template = self.get_default_no_data_title_template()
        elif alert_data.is_recovery:
            title_template = self.get_default_recovery_title_template()
        else:
            title_template = self.get_default_title_template()

        project_name = alert_data.project_name or ""
        project_name_prefix = f"[{alert_data.project_name}] " if alert_data.project_name else ""

        return title_template.format(
            metric_name=alert_data.metric_name,
            project_name=project_name,
            project_name_prefix=project_name_prefix,
        )

    def get_default_template(self) -> str:
        """
        Get default message template for anomaly alerts.

        Returns:
            Default template string
        """
        return (
            "🔴 {project_name_prefix}Alert: {metric_name}\n"
            "{description_line}"
            "{anomaly_lead}\n"
            "Rule: {rule_display}\n"
            "\n"
            "Value: {value_display} | Expected: {expected_range}\n"
            "Quorum: {detector_count}/{min_detectors} · {direction}\n"
            "Severity: {severity:.2f}\n"
            "{window_line}"
            "Detectors: {detector_name}\n"
            "Parameters: {detector_params}\n"
            "{dashboard_line}"
            "{help_line}"
            "{mentions_line}"
        )

    def get_default_recovery_template(self) -> str:
        """
        Get default message template for recovery alerts.

        Returns:
            Default recovery template string
        """
        return (
            "🟢 {project_name_prefix}Alert cleared: {metric_name}\n"
            "{description_line}"
            "{recovery_lead}\n"
            "Rule: {rule_display}\n"
            "\n"
            "Value: {value_display} | Expected: {expected_range}\n"
            "{window_line}"
            "Detectors: {detector_name}\n"
            "{dashboard_line}"
            "{help_line}"
            "{mentions_line}"
        )

    def get_default_title_template(self) -> str:
        """
        Get default title template for anomaly alerts.

        Used by channels that support separate title fields (e.g., webhook attachments).

        Returns:
            Default title template string
        """
        return "🔴 {project_name_prefix}Alert: {metric_name}"

    def get_default_recovery_title_template(self) -> str:
        """
        Get default title template for recovery alerts.

        Returns:
            Default recovery title template string
        """
        return "🟢 {project_name_prefix}Alert cleared: {metric_name}"

    def get_default_no_data_template(self) -> str:
        """
        Get default message template for no-data alerts.

        Used when ``no_data_alert: true`` and the latest expected interval
        has no datapoint (no row OR row with NULL/NaN value).
        """
        return (
            "🟡 {project_name_prefix}No data for metric: {metric_name}\n"
            "{description_line}"
            "Time: {timestamp}\n"
            "Status: query returned no datapoint for the latest interval\n"
            "{dashboard_line}"
            "{help_line}"
            "{mentions_line}"
        )

    def get_default_no_data_title_template(self) -> str:
        """Get default title template for no-data alerts."""
        return "🟡 {project_name_prefix}No data: {metric_name}"

    def get_default_error_template(self) -> str:
        """Default body template for project-level error alerts."""
        return (
            "🔵 {project_name_prefix}Pipeline failed for metric: {metric_name}\n"
            "{description_line}"
            "Time: {timestamp}\n"
            "Error: {error_type}: {error_message}\n"
            "{dashboard_line}"
            "{help_line}"
            "{mentions_line}"
        )

    def get_default_error_title_template(self) -> str:
        """Default title template for project-level error alerts.

        Includes the project name as a ``[name] `` prefix when set so
        multiple detectkit projects routed to the same alert channel
        stay distinguishable. The prefix collapses to an empty string
        when ``AlertData.project_name`` is None.
        """
        return "🔵 {project_name_prefix}Pipeline error: {metric_name}"

    def __repr__(self) -> str:
        """String representation of channel."""
        return f"{self.__class__.__name__}()"

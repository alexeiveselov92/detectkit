"""The read tools' descriptions — the text an MCP client shows the model.

Shared verbatim by stdio ``dtk mcp`` (:mod:`detectkit.mcp.server`) and the hosted
``dtk serve`` endpoint (:mod:`detectkit.serve.mcp_app`), so both describe the same
tool the same way. Kept byte-for-byte as the original inline docstrings
(indentation included), so the stdio server's tool listing is unchanged.
"""

from __future__ import annotations

TOOL_DESCRIPTIONS: dict[str, str] = {
    "list_metrics": """List the project's metrics (name, location, tags, detectors, alert rule).

        ``selector`` uses the same syntax as every ``dtk`` CLI command:
        ``"*"`` (default, every metric in this server's scope), a bare metric
        ``name``, a glob path like ``"critical/*.yml"``, or ``"tag:<tag>"``.
        Results are always intersected with the server's own startup
        ``--select`` scope — a selector can narrow that scope but never
        escape it. Returns each metric's name, its directory/file under
        ``metrics/``, tags, enabled flag, interval (seconds), configured
        detector types, a one-line alert-rule summary, and the declared
        ``lineage`` (``{measure, slice}`` or ``{ratio}``, else null).
        """,
    "get_metric": """Get one metric's full config: description, loading, detectors, alerting, SQL.

        Includes: description, tags, interval, loading params (start time,
        batch size, resolved data-maturity delay, resolved hybrid-mode
        ``source_profile`` NAME), seasonality columns, every detector's type
        + params, every alerting block (channels listed by NAME only — never
        channel connection details/secrets, which live in ``profiles.yml``
        and this tool never reads), ``ai_context``, the declared ``lineage``
        (what the metric counts: ``{measure, slice}``, or ``{ratio:
        {numerator, denominator}}``; null when undeclared), and the metric's SQL text
        (inline or read from ``query_file``). Raises if ``name`` isn't in
        this server's session scope.
        """,
    "get_metric_status": """Get one metric's live health: freshness, points, anomaly rate, alerts, quality.

        The same row ``dtk ui``'s overview table shows, computed by replaying
        alerts from stored detections (not by reading last-writer-wins alert
        state) over ``window`` — ``24h``, ``7d`` (default), ``30d``, ``90d``,
        ``all``, any duration like ``6h`` / ``2w``, or a UTC range
        ``2026-12-04T15:00..2026-12-05T09:00`` (the end may be ``now``). Includes last-datapoint lag, whether the pipeline
        lock is currently held, point/anomaly counts, per-day alert
        frequency, stale-detector-generation count, and (when
        ``incidents/<metric>/`` has labels) recall/false-alert-rate quality
        stats. Every timestamp is ISO-8601 UTC.
        """,
    "get_project_status": """Get the ``get_metric_status`` row for every metric matching ``selector``.

        Bounded like ``dtk ui``'s overview: computing every metric's row is
        expensive (it reads and replays detections), so results are capped at
        ``limit`` (default 50, hard cap 200) even though ``total_metrics``
        reports the full matched count. Raise ``limit`` — up to the cap — to
        see more; there is no further pagination. ``selector`` semantics and
        session-scope intersection match ``list_metrics``.
        """,
    "query_datapoints": """Raw loaded values for a metric: ``{timestamp, value}`` rows, newest first.

        ``from_ts``/``to_ts`` are ISO-8601 UTC (``2026-07-01T00:00:00Z``);
        both are inclusive and default to the ``limit``-sized window ending
        at the metric's last datapoint. ``limit`` defaults to 1000, hard cap
        5000 — for a longer span, page by moving ``to_ts`` backward. ``value``
        is ``null`` for a gap-filled missing point. A wide ``from_ts`` is
        clamped to the newest ``limit`` grid points before fetching (the
        response is capped to that many anyway, so nothing wider is ever
        returned) — for a longer span, page by moving ``to_ts`` backward
        instead of widening ``from_ts``.
        """,
    "query_detections": """Per-detector results for a metric: value, confidence band, anomaly flag; newest first.

        ``detector_id`` restricts to one detector generation (see
        ``get_metric_status``'s ``stale_detectors`` / ``list_metrics``'
        detector types to find one) — omitted, every stored generation is
        returned, which can include superseded configs after a retune.
        ``anomalies_only=true`` filters to flagged points. ``from_ts``/
        ``to_ts``/``limit`` match ``query_datapoints`` (limit default 1000,
        hard cap 5000), including the same wide-``from_ts`` clamp — **except**
        when ``anomalies_only=true``: a wide range combined with
        ``anomalies_only`` scans the full requested span before filtering,
        since anomalies can be sparse enough that clamping to the newest
        ``limit`` grid points first would miss ones further back.
        """,
    "replay_alerts": """Reconstruct the anomaly/recovery/no-data alert timeline a period actually fired.

        Uses the same pure replay engine ``dtk run --report`` and ``dtk ui``
        use — it re-walks the real decision logic (quorum, consecutive/
        fraction rule, cooldown, recovery) over stored detections, **not**
        ``_dtk_alert_states`` (last-writer-wins state, not an event log). No
        dispatch happens; this never sends a notification. ``from_ts``/
        ``to_ts`` are ISO-8601 UTC and default to the metric's usual report
        window when omitted. Each event carries ``kind`` (anomaly/recovery/
        no_data), ``direction``, ``value``, the confidence bounds, and —
        when resolved — the anomaly's ``onset`` and whether the streak length
        is a lower bound (``streak_capped``).
        """,
    "get_autotune_history": """List past ``dtk autotune`` runs for a metric, newest first.

        Each entry: run id/timestamp/status/mode/scoring metric/score, the
        chosen detector type + params + seasonality, and the winning
        ``detector_id``. ``limit`` defaults to 5 (hard cap 50).
        ``include_decision_log=true`` also returns the full per-stage
        decision log (seasonality search, detector selection, grid search,
        window selection) — large, so it's opt-in.
        """,
    "get_incidents": """Get the ground-truth incidents labeled for a metric via `dtk tune` (Label mode).

        Reads the newest versioned file under ``incidents/<metric>/`` (the
        same store ``dtk autotune`` auto-discovers) and returns each interval/
        point as ``{start, end, label}`` (a point is a degenerate span with
        ``start == end``). Returns an empty list when the metric has never
        been labeled — this is normal, not an error.
        """,
    "get_related_metrics": """How other metrics relate to this one by STRUCTURE: its family and its source tables.

        ``structural`` lists every metric related through declared
        ``lineage``: the family's ``total``, a coarser ``parent`` slice, finer
        ``slice``s inside this one, ``sibling`` slices of the same measure,
        ``ratio`` metrics built on the measure (``role`` numerator or
        denominator), or — for a ratio — each ``part``. These metrics move
        together BY CONSTRUCTION: their alerts are one event, never
        independent corroboration of each other. ``same_source`` lists metrics
        whose SQL reads the same table (a late or broken table takes them down
        together); tables most of the project reads (``shared_tables``, e.g. a
        calendar grid) don't count. ``sources_error`` says why tables are
        unknown (no ``sqlglot``: ``pip install 'detectkit[osi]'``, or SQL that
        doesn't parse). ``learned`` lists co-anomaly links ``dtk correlate``
        learned from history (evidence, not structure): ``direction`` ``out``
        = the other metric tends to break when this one does, ``in`` = the
        reverse, with ``share``, ``lift`` over chance, ``p_value`` and the
        typical ``lag_seconds``; empty when links were never learned.
        ``looks_derived`` lists metrics with NO declared lineage whose last 30
        days look structural (a lint, not a relation): ``role`` ``part`` = the
        other looks like a slice of this one, ``whole`` = this one looks like
        a slice of it, ``moves_together`` = their seasonal residuals correlate;
        treat them as possibly one event and suggest declaring ``lineage``.
        Raises if ``name`` isn't in this server's session scope.
        """,
    "list_anomaly_events": """What broke, grouped into EVENTS across metrics — newest first, over ``window``.

        An event groups anomaly (and no-data) episodes that overlap in time AND
        are related by structure: one ``lineage`` family (a total and its
        slices; a ratio and its parts) or a common source table. The
        ``headline`` is the family's total when it's in the event, else the
        largest deviation. When the project sets
        ``correlation.learned_links: true``, a link ``dtk correlate`` learned
        joins too (role/edge ``co_anomaly``). Overlap alone never merges: metrics that were
        anomalous at the same time without a structural link are listed in
        ``also_anomalous`` (worth a look, not proof of one cause). Each
        member says its ``role`` and whether it actually ``alerted``.
        Only events where at least one member alerted are listed;
        ``include_unalerted=true`` adds the blips the alert rule judged too
        small (they still join the grouping either way).
        ``window``: ``24h``, ``7d`` (default), ``30d``, ``90d``, ``all``, any
        duration like ``6h`` / ``2w``, or a UTC range ``<from>..<to|now>``;
        ``multi_metric=true`` keeps only events spanning several metrics;
        ``limit`` default 50, hard cap 500. Computed from stored detections,
        like ``replay_alerts``. Use ``get_anomaly_event`` for one event's detail.
        """,
    "get_anomaly_event": """One anomaly event in full: members, how they're linked, where it lives.

        ``event_id`` comes from ``list_anomaly_events`` with the SAME
        ``window`` (an id hashes the event's start and members, so a window
        that cuts the event differently gives another id). Returns every
        member's episode (start/end/points/direction/``deviation`` relative
        to the expected band center, ``alerted``, ``open``), for a slice its
        ``share_of_headline_deviation`` (which slice the event lives in), the
        ``edges`` that joined them (``lineage`` / ``same_source`` /
        ``co_anomaly`` with the learned evidence), and the
        ``also_anomalous`` neighbours with their own event ids.
        """,
    "list_alert_groups": """Alert groups: what reached a channel as ONE incident, across runs.

        With ``correlation.alert_grouping`` on, the alerts of one ``lineage``
        family on one channel are followed across ``dtk run``s: the first
        grouped message opens a group, later members join it with a
        follow-up, and one recovery goes out when the last member recovers.
        Each group has its ``family``, ``channel``, ``lead_metric``,
        ``status`` (``open`` / ``resolved`` / ``expired``), timing and
        ``members`` (first/last alert, recovered or still anomalous). Newest
        opened first, active within ``window`` (``24h``, ``7d`` default,
        ``30d``, ``90d``, ``all``, a duration or a ``<from>..<to>`` range); filter by ``status`` / ``family``;
        ``limit`` default 50, hard cap 500. Empty when the project doesn't
        group alerts. Not the ``dtk tune`` labels (that is ``get_incidents``).
        """,
    "get_alert_group": """One alert group in full, by ``group_id``.

        The id comes from ``list_alert_groups``, from an anomaly event's
        ``alert_groups`` field, or from ``dtk run --json``
        (``alert_groups[].incident_id``). Same shape as a
        ``list_alert_groups`` entry.
        """,
    "get_server_info": """Get this server's identity: detectkit version, project, profile/backend, scope.

        Includes ``read_only: true`` (always) and ``tables_ready`` (whether
        the internal tables exist yet — false before the first ``dtk run``).
        Useful as a first call to confirm which project/profile/selector
        scope this server session is bound to.
        """,
}

# The project-free tools (RFC 0005): the detectkit guides and a metric YAML check.
# Shared verbatim by stdio ``dtk mcp`` and ``dtk serve``'s ``/mcp``.
KNOWLEDGE_DESCRIPTIONS: dict[str, str] = {
    "list_guides": """List the detectkit guides for the installed version: start here.

        Reference guides (``overview``, ``cli``, ``project``, ``metrics``,
        ``detectors``, ``alerting``, ``autotune``) and step-by-step workflows
        (``workflow/setup-project``, ``workflow/new-metric``, ``workflow/tune``,
        ``workflow/autotune``, ``workflow/feedback``), each with a one-line
        summary, its size and its section headings. Works with no project open.
        """,
    "get_guide": """Read one detectkit guide, or one section of it.

        ``topic`` is a name from ``list_guides`` (``metrics``,
        ``workflow/new-metric``; a workflow may drop the ``workflow/`` prefix).
        ``section`` picks one heading (case and punctuation ignored, a unique
        prefix is enough), so a long guide can be read a part at a time.
        Read the matching guide before answering about configuration, flags or
        defaults; the text is the installed version's, so it matches the ``dtk``
        you run.
        """,
    "search_guides": """Find the guide sections that mention something, best match first.

        ``query`` is a few words or a field name (``loading_delay``,
        ``cooldown recovery``); every word must appear in the section. Returns
        the topic, the section heading and a snippet; read the section with
        ``get_guide(topic, section)``. ``limit`` default 8, at most 30.
        """,
    "validate_metric": """Check a metric YAML before writing it, the way ``dtk ui``'s editor does.

        ``yaml_text`` is the whole metric file. Validates the full metric config
        and builds every detector, so a bad parameter fails here rather than at
        the next ``dtk run``. Returns ``valid`` with the name, interval, detector
        types and alerting blocks, or ``valid: false`` with the reason. Writes
        nothing and needs no project or database; channel and profile names are
        not checked against ``profiles.yml``.
        """,
}

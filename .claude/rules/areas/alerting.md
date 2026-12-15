---
paths:
  - "detectkit/alerting/**"
  - "detectkit/orchestration/**"
  - "detectkit/cli/commands/run.py"
  - "detectkit/cli/commands/test_alert.py"
  - "detectkit/config/metric_config.py"
  - "detectkit/config/project_config.py"
  - "tests/unit/test_alert*"
  - "tests/unit/test_channel*"
  - "tests/unit/test_webhook*"
  - "tests/unit/test_discord*"
  - "tests/unit/test_teams*"
  - "tests/unit/test_googlechat*"
  - "tests/unit/test_ntfy*"
  - "tests/unit/test_no_data*"
  - "tests/unit/test_recovery*"
  - "docs/guides/alerting*.md"
  - "docs/guides/reading-alerts.md"
---

# Architecture — alerting

> Part of the contributor context, split out of the always-loaded core [architecture.md](../architecture.md). Claude Code loads this file when a session touches a matching path (`paths:` above). Facts about this area land **here**, never in the core. Keep it under 40 000 characters (`wc -m`).

## Alerting

The model is **alert-centric**: messages lead with the alert and the rule it
fired on; the anomaly is supporting evidence. The orchestrator
(`detectkit/alerting/orchestrator/`) is composed of mixins —
`_decision`, `_cooldown`, `_recovery`, `_dispatch`, `_replay`.

**The replay grid** (`_replay_grid`, v0.104.4) starts at the first boundary at or after
`start` on the phase of the first stored detection (else `grid_phase_seconds`): a
range ending now starts off the grid, and stepping from it (v0.97.0 – v0.104.3) met no
stored timestamp, so every surface showed no alerts.

`_replay.py` adds a **pure** `AlertOrchestrator.replay(detections, value_at,
start, end) -> list[ReplayedEvent]` that reconstructs the alert / recovery /
no-data timeline over a historical period from persisted detections by
re-walking the *same* decision logic (quorum / consecutive / cooldown / recovery
/ no-data) — **no channel dispatch, no `_dtk_alert_states` writes, no
wall-clock**. The reporting layer uses it to surface alerts (`_dtk_alert_states`
is last-writer-wins state, not an event log). It reuses the decision/builder
functions verbatim; `_resolve_incident` (`_recovery.py`) takes an optional
in-memory `records=` so recovery resolution stays DB-free during replay (the
production path is unchanged).

**Per-point quorum** (`_decision.py`): for each timestamp, the quorum is the set
of anomalous detections matching the `direction` policy —

- `up` / `down`: only that-direction anomalies count.
- `any`: every anomaly counts (an up- and a down-anomaly can together meet
  `min_detectors`).
- `same`: at least `min_detectors` must agree on **one** direction; the winning
  direction is then locked for the consecutive walk.

An alert fires only when the latest `consecutive_anomalies` timestamps each meet
the quorum **and** are exactly one metric interval apart (grid adjacency — a gap
breaks the chain). The payload is built from the highest-severity record of the
latest quorum, with deterministic tie-breaks (name, then id).

**Fraction alert window** (opt-in, OR-ed with the consecutive rule): the
`AlertConfig` pair `anomaly_window` (duration/seconds → grid points via
`AlertConditions.from_alert_config`, the single seam shared by
`_alert_step.py` and `builder.replay_alert_events`) + `min_anomaly_share`
(fraction in `(0, 1]`). `_decision._share_fire` fires when the share of
quorum-meeting grid slots over the trailing window reaches the threshold
**and** the latest point itself meets the quorum (a stale window never fires);
for `same` the direction locks from the latest quorum, exactly like the
consecutive walk. Missing slots count in the denominator only (an outage makes
the rule *harder* to fire). The fetch width is `conditions.lookback_points =
max(consecutive, window_points)` (recovery adds +5). Recovery gains
**hysteresis** (`_share_still_elevated`, live + replay): besides a clean
latest point, the window share must drop below **half** the threshold, so the
alert can't flap around the boundary. Share-fired payloads carry
`window_points`/`window_matched`/`min_anomaly_share`/`fired_by_share` on
`AlertData`; `consecutive_count` holds the matched count and the onset is the
oldest matched slot the window can see. The new fields join
`make_alert_config_id` **only when set**, so existing configs keep their ids
and alert state. The rule chip on every channel renders through the shared
`format_rule_display` (`channels/base.py`) → `{rule_display}` — legacy
configs render byte-identically; a share-configured config names both OR-ed
rules; a share-fired alert leads with the share rule and a window-story lead
sentence instead of the consecutive-duration one. Both optimization paths
tune the pair: supervised autotune sweeps it 2-D (window × share, OR-ed with
the chosen consecutive rule — see Auto-tuning), and the `dtk tune` cockpit
has anomaly-window/min-share rail controls whose fires the worker replays
with the same latest-point-gate/denominator semantics.

Other behaviors: **suppression** — `suppress_until` skips a config's alert step
entirely while `now <` the deadline (load/detect keep running); its accepted
spellings live in one seam, `parse_suppress_until` (`config/metric_config.py`),
shared by the `AlertConfig` validator and `_alert_step.py`, so a malformed value
is refused at config load / at a `dtk ui` save instead of raising mid-run out of
a strict `strptime` (it also accepts the date-only form the docs' own examples
use); **cooldown** (`_cooldown.py`) suppresses repeat alerts within
`alert_cooldown`, optionally reset on recovery; **recovery** (`_recovery.py`)
sends a direction-aware all-clear once per incident when `notify_on_recovery`.
Both rest on `_check_recovery_since_last_alert`, which reads only detections
**written after** the last alert (`created_after`): with none, it returns
`False` — no new data is not a recovery. Until v0.77.1 it returned `True`, so a
run between two data points reset the cooldown and re-alerted, or (cooldown
held, `notify_on_recovery`) sent an all-clear for a metric still breaching
(issue #200). The replay's `_replay_recovered` mirrors it (no causal detection
after the simulated alert → not recovered), so `track_resolution` doesn't close
an alert across a detection gap.
Its payload is **anchored on the incident's firing detector**: `_resolve_incident`
already re-walks the quorum to reconstruct the span, so it also returns that
quorum's `_primary_record`, and `_recovery_source` renders **that** detector's
band at the recovered point. Taking `detections[-1]` instead (the old behavior)
picked whichever `detector_id` sorted last in `get_recent_detections`'s
`ORDER BY timestamp DESC, detector_id` — so a metric pairing a MAD band with a
`manual_bounds` floor fired on `[249.34, 418.61]` and cleared on `>= 30.00`,
evidence from a detector that never fired (issue #159). A **one-sided** band
(`manual_bounds` with only `lower_bound`) is a band, not a missing one — the
no-band fallback requires *both* bounds absent, or every one-sided detector
would inherit an unrelated record's numbers. Note this is *rendering* only:
detectors stay **metric-level**, and a block quorums over all of them unless it sets
`detectors:` (below).
**Detector scope** (issue #160, v0.82.0). `AlertConfig.detectors` (types or 0-based
positions) → `MetricConfig.alert_detector_indexes` (validated at load: unknown /
ambiguous / out of range / fewer than `min_detectors` are refused) →
`alerting/scope.py:alert_detector_ids` (the ids via
`DetectorFactory.detector_id_for_config`) → the orchestrator's `detector_ids`.
`_OrchestratorBase._scoped` filters records wherever they enter: `should_alert`, the
streak, every recovery fetch (an empty scoped fetch is "not recovered", like #200),
`_build_recovery_data` and `replay`. `_alert_step`, `builder.replay_alert_events` and
the events' episode quorum (`queries._event_episodes`) pass it, so live, report, UI
and events agree. `make_alert_config_id` hashes `detectors` only when set.
**no-data** alerts fire when the latest expected datapoint is missing/NULL
(independent of quorum) — `get_last_complete_point` is both `loading_delay`- and
**grid-phase**-aware (two scalars ride as constructor state on the orchestrator,
so every call site, including the recovery mixin, agrees on the same boundary).
The delay shifts the effective now back; the **grid phase**
(`loading_start_time_epoch % interval`, resolved via `resolve_grid_phase_seconds`
— the mirror of `resolve_loading_delay_seconds`) then floors onto the metric's
**own** interval grid rather than plain epoch time, so the no-data check's
exact-timestamp lookup asks for a boundary the loader actually persisted. Without
it, a metric whose `loading_start_time` isn't epoch-aligned (e.g. `:07` on a
`10min` grid) would look up a boundary the loader never writes and false-fire
every cooldown cycle — issue #114 (phase 0 = the epoch grid, so epoch-aligned
metrics are unchanged; the anomaly/recovery/replay paths were never affected,
their fetches being `<=`-bounded not exact-match). State (last alert / recovery,
counts) is keyed by `alert_config_id` in `_dtk_alert_states`.

**Alert grouping** (opt-in, RFC 0002 phase 4a; `detectkit/alerting/grouping/`). With
the project's `correlation.alert_grouping` set, `dtk run` builds an `AlertGroupBuffer`
(`run.py:_alert_group_buffer`) over the run's **grouped** metrics
(`plan_alert_groups`: declared `lineage`, not opted out with the metric-level
`alert_grouping: false`, and another member of the family in the run; a ratio's family
is its numerator's). The alert decision is untouched: `_alert_step._send_alerts` /
`_maybe_send_recovery` decide exactly as before, then `_queue_for_grouping` hands a
grouped metric's anomaly alert or recovery to the buffer instead of dispatching
(no-data and errors never group). `run.py` flushes it once in `_run_impl`'s `finally`
(after the last metric, also after an abort): one message per **(kind, family,
channel)**, the lead chosen by `MemberInfo.rank` (total → shallower slice → ratio),
then severity, then name; the others ride as `AlertData.group` (`GroupMember`s carrying
their own full `AlertData`) and every renderer draws an "Also alerting" / "Also
recovered" section after Value / Expected only when `group` is set
(`BaseAlertChannel.group_rows` / `group_lines`, the `{also_*}` context keys; a custom
template without `{also_lines}` gets it appended by `format_message`). The
`alertmanager` webhook format emits each member as its own alert. State is stamped at
flush, only for delivered members, through the orchestrator's `mark_alert_sent` /
`mark_recovery_sent` (the halves `send_alerts` / `send_recovery` now call), so delivery
stays at-least-once. `--json` gains `alerts_folded` / `alert_groups` only with
grouping on.

**Incident state across runs** (RFC 0002 phase 4b, `grouping/incidents.py` +
`grouping/_incident_flush.py`). `_alert_group_buffer` passes `plan_alert_groups` the
project's metrics (`select_metrics("*")`; family size counts **enabled** grouped
metrics in the project, so a lone `--select`ed slice still joins), calls
`ensure_incident_table()` and hands the buffer an `IncidentTracker`; without one the
flush is the 4a loop, unchanged. With it, `flush_with_incidents` works per family
under a `_dtk_tasks` lock (`metric_name = detector_id = incident:<family>`,
`process_type = alert_grouping`; held → ~5 s of retries, then flush anyway) and per
channel: `tracker.current` reads the latest incident (`latest_incident`), writing an
`open` one idle for `max_open` as `expired` (lazy, no message); alerts with no live
incident send the 4a message and `open` it on delivery; with a live one (open, or
`resolved` < `window` ago) they send one follow-up via `compose(..., incident_note)`
and `join` it (reopening). Recoveries of members of an `open` incident fold silently
(`recover` + `save_member_recoveries`, stamped); when all members have recovered and
nobody fired, one incident recovery goes out if the lead member's stored
`notify_on_recovery` is set (lead = the incident's lead when it recovers in this run),
then `resolve`; a failed send writes nothing and stamps nothing (retried next run).
Other recoveries take the 4a path, sending only `PendingAlert.notify` ones (a non-notify
block's recovery is dropped unstamped). `_alert_step` evaluates recovery for grouped
members without `notify_on_recovery` too (`_tracks_incidents`). Rendering: the optional
`AlertData.incident_note` replaces `group_title`, and every renderer gates on
`AlertData.has_group_section` (`group` **or** the note) — Google Chat swaps the
decoratedText section for a textParagraph and Teams drops the empty FactSet when only
the note is set; Discord's empty field value becomes a zero-width space. Without a
note nothing renders differently. `--json` adds `incident_id` / `incident` per
`alert_groups` entry and a run-level `incidents` list (`tracker.events`).

Channels live in `detectkit/alerting/channels/` behind `BaseAlertChannel`;
`AlertChannelFactory` builds them with env-var interpolation. Implemented:
`mattermost`, `slack`, `telegram`, `email`, `webhook`, `discord`, `teams`,
`googlechat`, `ntfy` (Rocket.Chat needs no type of its own — its script-less
incoming webhook accepts the generic `webhook` channel's Slack-style
attachments payload; documented recipe). Every channel defaults
to the **detectkit brand identity** — name + avatar from `channels/branding.py`
(`BRAND_USERNAME`, `BRAND_ICON_URL`, a PNG served from the docs site, generated
by `website/scripts/make-bot-icon.mjs`). Webhook-family channels send the brand
avatar as `icon_url` (override per channel with `icon_url` / `icon_emoji` —
`icon_url` wins, and setting either opts out of the brand avatar); email sets a
`From` display name + an HTML body carrying the logo; Telegram can't override
its bot avatar (set in @BotFather). Project-level error
alerting (`ProjectConfig.error_alerting` → `error_dispatch.py`) notifies on
DB-down / DDL / runtime failures, including early CLI failures before any metric
runs.

**Channels wave 1** (`discord.py` / `teams.py` / `googlechat.py` / `ntfy.py`)
all render natively from the same `build_context` seam, same
`description → Rule → Value/Expected → links → tail` order (the Rule chip only
on anomaly/recovery), transport errors swallowed (`print` + `False`), platform
limits enforced defensively: **Discord** — one status-colored embed (int
color) whose verbose tail rides in a compact inline field grid (Discord has no
"Show more" fold), brand `username`/`avatar_url`, mentions in top-level
`content` + `allowed_mentions` (`<@id>` pings pass through verbatim; bare
names render but don't ping), per-part caps plus the 6000-char embed-total
budget with newline-boundary truncation. **Teams** — the Power Automate
Workflows webhook path (the retired O365 connector's MessageCard payloads are
dead): `{type: message, attachments: [Adaptive Card 1.4]}`, status via
TextBlock color (Attention/Good/Warning/Accent), FactSet evidence,
`Action.OpenUrl` links; posts under the flow's identity — no branding, and
mentions render as plain text (real pings would need AAD-id mention
entities). **Google Chat** — space incoming webhook, Cards v2 only: brand
avatar + `detectkit · <project>` in the card header, HTML-escaped
`decoratedText` evidence rows (`<br>` not `\n`), `buttonList` links (button
text is plain text — deliberately unescaped), `<users/all>`/`<users/USER_ID>`
mention tokens in top-level `text` (the only place a ping fires). **ntfy** —
JSON publish to the server root (headers can't carry UTF-8): per-kind
priority (anomaly/error 4, else 3; a `priority` knob overrides only
anomaly/error) and tag emoji as the status cue (the title's status dot is
stripped so the glyph isn't doubled), `click` = dashboard, up to 3 view
actions, Bearer-token or basic auth, 3800-byte message cap.

**Default rendering is platform-native** (no custom `template`). The value
computation behind all of it is shared: `BaseAlertChannel.build_context` is the
single source feeding both custom templates and native rendering. A metric's OSI
`ai_context.synonyms` (`MetricConfig.ai_context`, mirroring the Open Semantic
Interchange `ai_context` shape — `instructions`/`synonyms`/`examples`, accepting a
bare string → `instructions`) ride through to `build_context` as the **opt-in**
`{synonyms}` / `{synonyms_line}` variables (stamped via `AlertData.ai_synonyms`,
`_alert_step.py` → `_OrchestratorBase`), but the **default** templates and native
renderers deliberately do **not** render them — so existing alerts stay
byte-identical and a custom `template` opts in. `ai_context` is descriptive only:
it never touches the pipeline, `detector_id`, or alert decisions; it is also baked
into the `dtk tune` cockpit payload (read-only grounding). This is detectkit's
first, additive step of OSI support — no runtime dependency on OSI. Every alert
title/headline leads with a colored **status circle** so the status reads from
color alone — 🔴 anomaly, 🟢 recovery, 🟡 no-data, 🔵 pipeline error
(`BaseAlertChannel._STATUS_EMOJI` / `status_color`, kept in sync with the
`--st-*` brand tokens). It then leads with the **project name** as a
`{project_name_prefix}` (`[name] `) on every kind, so multiple projects sharing
one channel stay distinct while keeping the brand bot name + avatar. The
orchestrator stamps `AlertData.project_name` from `ProjectConfig.name`
(`_alert_step.py` → `_OrchestratorBase`); the webhook/email footers also pair it
with the brand name (`detectkit · <project>`). Direct-API callers leave it
`None` and render unchanged.

- **Slack / Mattermost / generic webhook** (all via `WebhookChannel`) render an
  alert as **one status-colored attachment** whose whole body rides in a single
  markdown `text` block, ordered **most-important-first** so the platform's
  native fold hides the verbose tail and nothing else. This mirrors a reference
  AlertManager alert: one block, one color (the left accent bar), collapsed
  behind **"Show more"** when long. The body order is: the markdown lead (the
  duration sentence, see "Incident timing" below) with the **Rule** chip beneath
  it → **Value / Expected** → the compact **Links** line (dashboard + extra links
  + the "how to read this alert" guide as clickable labels, never raw URLs) → then
  the verbose tail (Quorum / Severity / the anomalous span — Anomaly began →
  Latest reading; began → fired → recovered on recovery — / Detectors /
  Parameters as a fenced code block). The title (clickable, linking to
  `dashboard_url` when set) leads above it all. This works because both clients
  fold **only** the attachment's `text` and render the `title`, the color bar and
  the **`footer`** *outside* that fold (Slack collapses `text` above 700 chars /
  5 line breaks; Mattermost wraps only the `text` in its `maxHeight`-200px
  `<ShowMore>` — `fields`/`footer`/`title` are siblings rendered after it). So the
  branded **footer + footer_icon (the brand logo)** rides on that single
  attachment and **stays visible even when the body is collapsed** — the prior
  two-card split (a neutral second attachment with the tail) is gone, because it
  read as a second, differently-colored alert and its short `text` never tripped
  the fold. No-data / error stay short, single un-folded cards; a long anomaly (or
  a full onset → fired → recovered recovery) folds its tail.
  `@mentions` ride in the **top-level** message text so they notify on Slack. A
  custom `template` still renders as a single plain text-only attachment (the raw
  template replaces the structured lead/Value/tail sections; color/title/branding
  kept). The generic webhook channel (`type: webhook` only) additionally takes a
  `format` knob — `attachments` (default, the rendering above, unchanged) /
  `json` (a versioned structured event, `schema_version: 1`) /
  `alertmanager` (a Prometheus Alertmanager webhook-receiver payload, v4 —
  trigger/resolve pairs sharing identical labels/fingerprint) — and an optional
  `secret` that HMAC-SHA256-signs the raw request body into
  `X-Detectkit-Signature-256`; `json`/`alertmanager` bypass the attachment
  rendering entirely and ignore a custom `template`.
- **Telegram** defaults to `parse_mode: HTML` (was Markdown). The default
  message is structured and HTML-escaped: a colored status dot (red anomaly /
  green recovery / yellow no-data / blue error), a bold headline, the lead +
  rule, then evidence in `<code>` (value / expected / quorum / severity /
  began → latest / detector / params), an inline "Open dashboard" link, then
  mentions. This fixes a real bug — the old Markdown mode raised `can't parse
  entities` on params JSON containing underscores (e.g. `window_size`). Custom
  templates are sent verbatim under the parse mode (so keep them HTML-safe; set
  `parse_mode: Markdown` for the old behavior).
- **Email** sends a branded HTML card (inline-CSS, table-based, Outlook-safe) —
  colored accent + status pill, the metric, the lead + Rule chip, a 2-col stat
  grid (value / expected / severity / quorum / anomaly began / latest reading;
  began / alert fired / recovered on recovery), a monospace
  params box, an optional "Open dashboard" button, and a footer; the plain-text
  body remains the multipart fallback.

**Message order is uniform** — `description → Rule → Value/Expected` on every
channel and for both anomaly and recovery (previously the anomaly led with the
Rule, recovery with the description; now both lead with the description). The
**firing rule is set apart uniformly**: a bold **Rule** label + an inline-code
chip (`min_detectors=… · direction=… · consecutive=…`). Bold is platform-aware
on webhook channels (`*Rule*` Slack mrkdwn vs `**Rule**` Mattermost/generic
CommonMark, via `WebhookChannel._bold`, mirroring `_link_markup`); Telegram
renders `<b>Rule</b> <code>…</code>`; email renders the same bold-label +
monospace chip via `EmailChannel._rule_html`. The backtick/`<code>` chip renders
identically everywhere; custom templates and the plain-text fallbacks follow the
same order.

**Incident timing — "how long has this been going on".** Every default-rendered
anomaly leads with a plain-language sentence — `Anomalous for 2h 30m — 15
consecutive 10min intervals.` — that surfaces the metric **interval**, the
**true streak length** and the wall-clock **duration**; the **Anomaly began /
Latest reading** fields bound the span. The timing labels are deliberately
self-describing so a stakeholder can't misread the onset as the alert-fire
moment: **Anomaly began** is the resolved onset (first anomalous point), **not**
when the alert fired. Recovery shows the fuller **began → fired → recovered**
timeline (`Incident lasted …`): **Alert fired** is the on-grid moment the rule
first tripped, computed in `build_context` as `onset + (consecutive_required −
1) × interval` (so no orchestrator change), exposed as `fired_display` and
omitted when the run is capped (onset is only a lower bound) or timing isn't
wired in; the firing message doesn't show it (it coincides with the latest
point). The decision only needs `consecutive_anomalies` points, so the *true*
streak/onset is resolved **only when an alert fires/clears**: `_decision.py`
(`_resolve_streak`) and `_recovery.py` (`_resolve_incident`) load up to
`STREAK_LOOKBACK_POINTS` (`_base.py`) detections and re-walk the same
direction-aware quorum logic; a run older than the window renders as `over …`.
The result rides on `AlertData.interval_seconds` / `onset_timestamp` /
`streak_capped` (`consecutive_count` now carries the *true* streak), and
`BaseAlertChannel.build_context` turns it into the shared `anomaly_lead` /
`recovery_lead` / `window_line` / `duration_display` / `fired_display` values.
The hot no-alert path is untouched (no extra query).

Two `AlertConfig` fields (`detectkit/config/metric_config.py`) drive the action
links, surfaced as first-class actions on every channel: **`dashboard_url`** (a
dashboard/runbook URL — clickable title on webhook channels, inline link on
Telegram, an "Open dashboard" button in email, and exposed to templates as
`{dashboard_url}` / `{dashboard_line}`) and **`links`** (a `{label: url}` map of
extra links appended alongside it).

Separately, every default-rendered alert also carries a **"How to read this
alert"** help link aimed at non-operator stakeholders. On webhook channels it
joins `dashboard_url` + `links` in one compact **Links** field of clickable
labels (never raw URLs — a Grafana URL can be paragraph-long; rendered with
`_link_markup` in Slack `<url|label>` vs Mattermost markdown-link syntax); it is
a links-line entry on Telegram, a footer link in email, and
`{help_url}` / `{help_line}` for templates. It defaults to the
brand guide (`BRAND_ALERT_GUIDE_URL` → the `/guides/reading-alerts/` docs page,
in `channels/branding.py`) and is controlled **project-wide** by
`ProjectConfig.alert_help_url` (tri-state: unset → default guide, a URL → your
own runbook, `false` → hide). `resolve_alert_help_url()` resolves it; the
orchestrator (and the error-dispatch path) stamps the result onto
`AlertData.help_url`. Unlike `dashboard_url`/`links`, it is a project-level
constant rather than per-`AlertConfig`.

**The web link** (v0.87.0). `ProjectConfig.web_url` (`resolve_web_url`: `${VAR}` read,
an empty or unset variable ⇒ `None`, http(s) only, trailing `/` dropped) is where
`dtk serve`'s `/ui` lives. `_alert_step._with_web_link` adds `WEB_LINK_LABEL` ("Open in
detectkit", `branding.py`) → `metric_web_url(web_url, project, metric)`
(`<web_url>/ui/<project>?metric=<m>`, both quoted) to the block's `links`, so every
channel renders it through the existing links path. Unset ⇒ the same dict object,
byte-identical messages; a block label of the same name wins. Not hashed into any id.
`dtk test-alert` resolves it from the raw project dict (`_preview_links`). The page
opens `?metric=` as the detail overlay on boot and drops the param on close.

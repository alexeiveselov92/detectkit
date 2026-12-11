# RFC 0002 · Anomaly correlation: metric lineage, incidents, learned links

**Status:** Shipped ✅ 2026-12-10 — phase 0 (benchmark) ✅ 2026-12-01 · phase 1 lineage: core v0.71.0, Builder + `dtk osi import` v0.80.0 ✅ 2026-12-10 · phase 2 events v0.72.0–v0.74.0 ✅ 2026-12-03 · phase 3 learned links v0.75.0 + lint v0.76.0 ✅ 2026-12-03 · phase 4 alert grouping: 4a v0.77.0, 4b v0.78.0, 4c v0.79.0 ✅ 2026-12-10 · **Epic:** — · **Cases:** C-003

## Problem

Every metric alerts alone. When the product has a bad hour, the channel gets one alert
per metric that noticed: sessions, room entries, rounds, registrations, each in its own
message, and nothing says they are one event. An agent asking "what else is broken right
now, and is it the same thing?" has no answer either. RFC 0003 made each metric's
monitor right out of the box. This RFC is about the step after that: one event, one
incident, with the reason the metrics belong together.

The shape of the pool is about to change. So far production monitoring has been a small,
hand-picked set: because onboarding and tuning were manual, people chose metrics that
are *different* from each other, each lighting up a different kind of problem. With
automatic onboarding (RFC 0003's goal) the pool grows by the hundred, and much of it is
a **measure plus its slices**: purchases, purchases per payment provider; sessions,
sessions per region. Those metrics correlate **by construction**: a slice is literally
part of the total. Two things go wrong when nobody curates the pool by hand:

1. **Alert storms by arithmetic.** A drop in the total fires the total and every slice
   it lives in.
2. **False evidence.** A correlation engine that learns from history "discovers" that a
   total and its slices move together and counts them as independent confirmation. That
   inflates every incident they touch and drowns the cross-measure links that carry
   information.

The platform has to **guarantee** that derived metrics are never mistaken for related
ones, because nobody will be there to check.

**Case C-003** (generic form). A hand-picked production set of 14 ten-minute product
metrics. A probe ran each metric's production detectors over 42 days and matched anomaly
episodes across metrics (±2 intervals, against a circular-shift null):
- **Activity counts from different event tables break together.** An alert-like
  episode of one overlaps an episode of another in 0.86–0.98 of cases, against about
  0.3 by chance (p < 0.001). Their hour-of-day residuals correlate at 0.72–0.83.
- **A total built from two partition slices of one measure** correlates with its
  dominant slice at **0.998**, but with its minor slice at only **0.84**. That is
  inside the range of genuinely different measures.

So statistics can spot derivation from a dominant slice, but derivation from a minor
slice looks exactly like a real link between different measures. **Lineage has to be
known, not inferred.**

## Prior art

- **Prometheus Alertmanager.** It groups by declared labels (`group_by`, `group_wait`)
  and has **inhibition rules**: a source alert mutes target alerts that share labels.
  Structure is declared, nothing is learned. *Take:* declared structure and parent
  inhibition (phase 4). *Leave:* everything has to be hand-written per rule.
- **PagerDuty Event Intelligence / intelligent alert grouping.** Time-window, content
  and history-learned grouping. *Take:* time windows plus co-occurrence learned from
  history. *Leave:* opaque models; a grouping must name its reason.
- **Datadog Watchdog / event correlation.** It leans on topology the platform already
  knows (service maps, tags) before statistics. *Take:* known structure first.
- **Anodot.** Groups anomalies across metrics that share dimensions and co-occur.
  *Take:* dimension-aware grouping, which is what a measure plus slices is.
- **Multi-dimensional root-cause localization** (Adtributor, NSDI 2014; iDice;
  HotSpot; Squeeze). Explains a total's anomaly by the slices that account for it
  (explanatory power, surprise). *Take:* the simple form of explanatory power, to name
  the slice an incident lives in.
- **Semantic layers** (dbt MetricFlow, Cube, OSI). A metric is a measure plus filters
  plus dimensions. That *is* lineage, and an automated onboarding generator has it in
  hand. *Take:* lineage is written by whoever generates the metric; `dtk osi import`
  can fill it.

## Design

Two kinds of relation, kept apart everywhere:

- **Structural** — declared from definitions, validated, deterministic. A slice and
  its total, siblings of one measure, a ratio and its parts, metrics fed by the same
  source table. **Never learned.**
- **Observed** — learned from co-anomaly history, statistical and advisory, always
  shown with its evidence. **Never allowed to stand in for structure.**

Everything is read-side first: a pure computation over stored detections, like the
alert replay. Alert grouping comes last and is opt-in. No phase changes a `detector_id`,
an `alert_config_id` or an alert decision until a project turns grouping on.

### 1. Lineage: declared, validated, required when automated

A metric may declare what it counts:

```yaml
name: purchases__provider_a
lineage:
  measure: purchases_completed      # what is counted, independent of how it's sliced
  slice: {provider: a}              # the filter that makes it a part of the measure
```

```yaml
name: sessions_per_user
lineage:
  ratio: {numerator: sessions_started, denominator: active_users}
```

- **Family.** Metrics sharing a `measure` form a family. Within it, slices order by
  inclusion: `{}` is the total, `{provider: a}` a child, `{provider: a, region: x}` a
  grandchild. Siblings share a parent slice. A family may have no total in the pool
  (two partition slices only); it is still one family.
- **Ratios** link to the families of their numerator and denominator as *derived*
  members.
- **Validation at project load** (`validate_project_metrics`):
  - same `measure` and same `slice` → error, a duplicate definition;
  - a slice key spelled two ways in one family → error;
  - a `ratio` naming a measure nobody declares → warning.
- **The guarantee for automation.** A project setting `lineage: required` makes a
  metric without a `lineage` block fail to load. An onboarding generator always writes
  it, because it generates the SQL *from* the measure and the slice. A hand-written
  metric declares it, or declares `lineage: {measure: <own name>}` to say "standalone".
  Default: optional. Nothing changes for existing projects.
- **Source tables.** Table references are extracted from the metric's SQL when the
  optional `sqlglot` is installed (`[osi]`). Syntax is reliable at that level, unlike
  measures and filters. They feed *common-cause* grouping: a late or broken upstream
  table shows up as many metrics going no-data together (Case C-001's shape).
- **Where it shows.** `get_metric` / `list_metrics` (MCP, `/api/v1`), the `dtk ui`
  editor (a Builder section, preserved verbatim otherwise), and a new
  `get_related_metrics(metric)` read: the family tree plus same-source metrics,
  structural only in phase 1.
- `lineage` is metadata. It is not hashed into any id.

### 2. Incidents on read: episodes, families, clusters

A pure function over a window, like `replay_alerts`:

- **Episode.** A maximal anomaly streak of one metric, built from the same quorum the
  alert decision uses (direction, `min_detectors`), plus no-data episodes. Episodes are
  label-free.
- **Family collapse.** Overlapping episodes (± a tolerance, default 2 intervals) inside
  one family merge into one *family episode*:
  - **headline:** the highest anomalous node;
  - **localization:** the anomalous slices with their share of the parent's
    deviation (explanatory power);
  - a child-only episode reads "localized to slice X, total within band".
- **Cluster.** Family episodes in one **scope** that overlap in time are joined into an
  *incident* by connected components over edges. Each edge carries its reason:
  `lineage`, `same_source`, `co_anomaly` (a learned link, phase 3) or `declared` (a
  link a person pinned in config). **Time overlap alone never merges.** Phase 0
  measured why: "merge whatever overlaps" scores F1 0.91 at 13 metrics but falls to
  precision 0.18 at 43, because unrelated events that happen together get welded into
  one incident. Overlapping episodes with no edge are listed on the incident as
  **"also anomalous at the same time"**: visible to people and agents, but not merged.
  The scope is the project by default, or the metrics sharing one of
  `correlation.scope_tags`.
- **The incident's shape:**
  - an id (a hash of its members and its start);
  - start, end, open;
  - the headline metric;
  - members as `{metric, role: total|slice|derived|correlated, episode, deviation}`;
  - edges as `{a, b, reason, evidence}`.
- **Rendered:**
  - MCP `list_incidents(window, scope)` and `get_incident(id)`;
  - the same through `/api/v1`;
  - an incidents view in the web (`dtk ui` and `dtk serve`);
  - the per-metric report says "part of incident … with …".

  This is the context agents need: what broke together, how it is related, and on
  what evidence.

### 3. Learned links (advisory) and the "looks derived" lint

- **`dtk correlate`** is an offline job, advisory like autotune. For every pair of
  families in a scope it measures episode co-occurrence: the share of A's episodes
  that overlap B's, against a circular-shift null. It also estimates the lag.
- **Kept links.** A link is kept when p < 0.01, there are at least 5 episodes and the
  lift is at least 2. Links are directional, because co-breaking is asymmetric.
- **Stored** in `_dtk_metric_links`, created only when correlation is enabled. Links
  are re-learned on each run and pruned by `dtk clean`.
- **Clustering use.** A learned link is what merges two families: it turns an "also
  anomalous at the same time" neighbour into a `co_anomaly` member.
- **Never inside a family.** A learned link is not computed inside a family. There the
  relation is already known, and counting it would be the false evidence this RFC
  exists to prevent.
- **"Looks derived" lint.** For pairs without declared lineage, it flags a relation
  that looks structural:
  - value(B) ≤ value(A) at ≥ 99 % of points with a stable share, or
  - residual correlation ≥ 0.95.

  The flag reads "declare lineage, or confirm these are independent". It shows in
  `dtk ui` / MCP and as a `dtk lineage check` exit code an onboarding pipeline gates
  on. C-003 shows why this is a **net, not the guarantee**: it catches the dominant
  slice at 0.998 and misses the minor one at 0.84.

### 4. Alert grouping (opt-in)

```yaml
# detectkit_project.yml
correlation:
  alert_grouping:
    window: 30min           # how long a resolved incident stays joinable (default 30min)
    max_open: 24h           # an incident with no member activity this long closes silently
```

```yaml
# a metric that must always alert on its own
alert_grouping: false
```

This is the one phase that changes what reaches a channel, so the rules below are
written for that: nothing is lost, nothing goes out twice, and a project that doesn't
set `alert_grouping` behaves byte-identically.

**What groups.**
- **Declared lineage only.** A metric's group is its lineage family (a ratio's is its
  numerator's, `LineageConfig.family`), so every metric belongs to exactly one group.
  Same-source and learned links stay on the read side: a statistic that can be wrong
  doesn't get to silence a page. `config/lineage.py` is already a pipeline module, so
  the alert path imports nothing from `control/` and nothing needs sqlglot.
- **Anomaly alerts and their recoveries only.** No-data and pipeline-error alerts keep
  today's path (the project-level error alert already covers a source going down).
- **Bypass.** A metric without `lineage`, a family with one member in the run, or
  a metric with `alert_grouping: false` alerts exactly as today, at the moment its
  alert step decides. The opt-out is a metric-level field, so no `AlertConfig` and no
  `alert_config_id` changes.
- **Per channel.** The unit is a *(family, channel)* pair. A slice routed to a team
  channel the total doesn't reach still gets its own message there; folding never
  drops a delivery.

**The decision doesn't change.** Each metric's alert step decides exactly as before:
the same quorum, consecutive and fraction rules, cooldown, and no-data check. Grouping
acts after the decision, on dispatch only. The replay, the reports, `dtk ui` and the
events read are untouched: they show per-metric alerts as before.

**Within one `dtk run` (phase 4a).**
- **Buffer, then flush.** A grouped metric's alert step puts its fired alert (and its
  recovery) in a run-level buffer instead of sending it. `dtk run` flushes the buffer
  once, after the last metric, and also when a run aborts on an error alert, so a
  decision that was made is always delivered.
- **One message per (family, channel) per run.** The **lead** is the family total if
  it fired, else the highest node that fired (a parent before its children), else the
  highest severity; ties break by name. The lead's message is today's message for the
  lead, plus an **"Also alerting"** section after Value / Expected: one line per other
  member, with its slice, value, deviation from the band center and how long it has
  been anomalous ("provider a −80 % · 40m"). A group of one is today's message,
  unchanged. A metric whose several alerting blocks reach the same channel appears once
  in that group, by its highest-severity alert. The lead's block supplies the template,
  `dashboard_url` and `links`.
- **Recoveries group the same way**: one message per (family, channel) per run, the
  lead's recovery plus "Also recovered".
- **State.** Every member's `_dtk_alert_states` is stamped as if its own alert went
  out (cooldown and recovery keep working per metric), but only when the message that
  carries it was delivered. State is written at flush, not at decision: a process that
  dies before the flush leaves no stamp, so the next run fires again. Delivery is
  at-least-once, as today.
- **Mentions** are the union of the members' mentions on that channel, so nobody who
  would have been pinged loses the ping.
- **Rendering.** `AlertData` gains an optional `group` (members with their display
  fields; empty by default), and `build_context` gains `{also_lines}` /
  `{also_count}`. Every native renderer draws the section only when `group` is set, so
  an ungrouped message stays byte-identical. Slack/Mattermost put it in the attachment
  body before the folded tail; Discord as an embed field; Teams as a FactSet; Google
  Chat as decoratedText rows; Telegram and email as their own block; ntfy as lines.
  A custom `template` that doesn't reference `{also_lines}` gets the section appended
  after its body. The webhook `json` format adds a `group` object (schema version
  stays 1, the field is additive). The `alertmanager` format sends every member as its
  own alert in `alerts[]` with `groupLabels: {family}`: the payload is a group by
  design, and each member keeps its own fingerprint, so trigger and resolve still
  pair.
- **`dtk run --json`.** Each metric gains `alerts_folded` (alerts carried in another
  metric's message); `alerts_sent` keeps meaning messages that went out for that
  metric. The run summary adds `alert_groups`. All additive, only with grouping on.
  The human log shows "queued for grouping" in the metric's ALERT block and one
  `ALERT GROUPS` block at the end.

**Across runs: incident state (phase 4b).**
- **`_dtk_incident_state`**, created only when `alert_grouping` is set (the
  `_dtk_metric_links` pattern: never by `ensure_tables()`). One row per incident:
  `incident_id`, `family`, `channel`, `lead_metric`, `opened_at`, `last_activity_at`,
  `members_json` (per member: first and last alert, recovered at), `status`
  (`open` / `resolved` / `expired`), `closed_at`, `updated_at`;
  `ReplacingMergeTree(updated_at)`.
- **Joining.** At flush, a (family, channel) group whose family has an open incident
  on that channel — or one resolved less than `window` ago — joins it instead of
  opening a new one. Its message is a short **follow-up** that names the incident's
  lead and when it opened, then lists the new members ("↳ joins: purchases (opened
  14:10) · provider a −80 % · 40m"). At most one follow-up per incident per run. A
  member re-firing after its cooldown is a line in the follow-up, not a fresh alert.
- **Resolution.** With grouping on, the alert step evaluates every grouped member's
  recovery condition whether or not that block sets `notify_on_recovery`, so the
  incident knows who is still anomalous. Member recoveries fold silently into the
  incident (their recovery state is stamped). When the last member recovers, one
  **incident recovery** goes out, if the lead's block sets `notify_on_recovery`: how
  long it lasted, who took part. An incident with no member activity for `max_open`
  closes as `expired` without a message (a member deleted or disabled mid-incident).
- **Concurrency.** Two `dtk run` processes with different selectors can flush the same
  family. The flush takes a `_dtk_tasks` lock per family (`detector_id =
  incident:<family>`, the self-healing pipeline lock), so one of them opens the
  incident and the other joins it.
- **Isolation.** The grouping code lives in `detectkit/alerting/grouping/`. The
  pipeline still imports nothing from `control/`, `mcp/` or `serve/`. `dtk clean`
  prunes incidents whose members are all orphaned.

**Reads (phase 4c, optional).** `list_alert_incidents` / `get_alert_incident` over
`_dtk_incident_state` (MCP, `/api/v1`, the `dtk ui` Events view marks events that
were delivered as one incident). Only if real use asks for it: the events read
already answers "what broke together".

### Compatibility

- Every piece is opt-in:
  - the `lineage` block is optional and unhashed;
  - `lineage: required` and `correlation:` are new project settings;
  - the new tables are created only when correlation is enabled.
- Detectors, `detector_id`, `alert_config_id`, the alert decision and the existing MCP
  tools are unchanged. New reads are new tools.
- The pipeline never imports the correlation module (the isolation test pattern of
  `control/`, `mcp/` and `serve/`). Phase 4's grouping lives in
  `detectkit/alerting/grouping/` and reads only declared lineage from `config/`.
- Without `correlation.alert_grouping` the alert step sends at decision time exactly
  as today (locked by a byte-identity test over every channel's payload). With it,
  only dispatch changes; the alert decision, the ids and the replay don't.

## Alternatives considered

- **Learn every relation statistically** (cluster the correlation matrix of raw series
  or residuals). Rejected: C-003 shows a minor slice can't be told from a real
  cross-measure link, and raw levels correlate through the daily rhythm alone.
- **Infer measure and slice by parsing SQL.** Rejected as the guarantee: hand-written
  SQL is arbitrary (joins, CTEs, dialects), and a wrong guess is silent. Used only for
  table-level sources, where parsing is reliable.
- **Multi-series metrics** (one config, a dimension, N series). A bigger pipeline change
  (one config → many detector streams). It may come later; `lineage` stays compatible,
  since the generated series would carry it implicitly.
- **Causal discovery** (PC-style graph search). Needs far more incidents than a
  monitoring pool has, and its output can't be explained in one line.
- **Correlate raw anomaly flags instead of episodes.** Flags over-count long incidents
  and under-count short ones; episodes match how people count incidents.

## Open questions

1. **Lineage in each YAML or in one `families.yml`?** Per metric keeps a generated
   metric self-describing. A family file is easier to review in bulk. *Proposal:* per
   metric; a family view in the web.
2. **Episode source.** Alert-level (quorum + consecutive) or detector-level flags?
   *Proposal:* the alert quorum without the consecutive rule, so short co-breaks still
   join; the incident marks which members actually alerted.
3. **Scope.** Tags, an explicit `correlation.scope`, or the whole project? *Proposal:*
   project by default, `scope_tags` to split.
4. **Learned links: a table or a PR-reviewed file?** They change with every run.
   *Proposal:* a table, shown with evidence; a person can pin or ban a link in config.
5. **Grouping: fold or annotate?** Folding slices into the total's message is quieter.
   Annotating keeps every metric's own alert. *Proposal:* fold, with a per-metric
   opt-out. **Decided 2026-12-03:** fold, per (family, channel), with the metric-level
   `alert_grouping: false` opt-out; no message waits for the next run, and only declared
   lineage groups (section 4).
6. **Ratios.** Does a ratio join an incident only through its parts, or on its own
   episodes too? **Decided 2026-12-03** for alert grouping: a ratio groups with its
   numerator's family (`LineageConfig.family`), so every metric has exactly one group.
   The events read (phase 2) keeps linking it to both parts.

## Phases

- [x] **Phase 0 — Benchmark** ✅ 2026-12-01. `benchmarks/correlation_audit.py` +
  `correlation_synth.py`: synthetic products shaped like C-003 plus onboarding (a total
  with partition slices, a ratio, cross-measure activity, independent metrics, a shared
  source, background single-metric life), alerts as the unit, pairwise scoring
  (results in `benchmarks/README.md`). What it settled:
  - **time overlap alone must not merge** (precision 0.86 → 0.18 as the pool grows from
    13 to 43 metrics), so phase 2 shows it but doesn't cluster on it;
  - **without lineage 11–22 % of learned links are structural** (false evidence); with
    lineage, 0 %, and grouping is as good or better (F1 0.94 vs 0.92; 0.83 vs 0.82);
  - **lineage carries the cold start**: with one week of history, learned links find
    28 % of cross-measure relations, and lineage + learned scores F1 0.66 against
    0.48 for learned alone;
  - **the lint is a net**: it flags the 0.88-share slice 8/8 and every slice at 0.6 or
    below 0/32 (C-003's real series: 0.998 vs 0.84).
- [x] **Phase 1 — Lineage.** ✅ 2026-12-10
  - [x] the `lineage` block, validation, families, `lineage: required`, and
    `dtk lineage [--json]` (the whole-project check an onboarding pipeline gates on;
    project load checks the metrics a command loads);
  - [x] source tables from SQL (`semantic/sources.py`). On production SQL a
    calendar grid table turned out to be read by 13 of 14 metrics, so a table read by
    more than half of the scope (and at least 3 metrics) is a **shared dimension**:
    listed as `shared_tables`, never a `same_source` relation;
  - [x] lineage in `get_metric` / `list_metrics`;
  - [x] `get_related_metrics` (structural), the 11th read tool, also at
    `/api/v1/…/metrics/{m}/related`;
  - [x] the Builder section in the `dtk ui` editor ✅ 2026-12-10 (v0.80.0): not
    declared / measure + slice rows / ratio; a block of another shape stays a
    preserved field and locks the section;
  - [x] `dtk osi import` fills `lineage` from the OSI metric ✅ 2026-12-10 (v0.80.0):
    unfiltered = the measure's total, `--slice k=v` a slice, `--where` without
    `--slice` writes none (with a note), and the detectkit extension's `lineage` wins
    (`dtk osi export` writes it there).
- [x] **Phase 2 — Incidents on read.** ✅ 2026-12-03. The tools are named **`list_anomaly_events` /
  `get_anomaly_event`**, because `get_incidents` already means the labeled incidents
  of `dtk tune`.
  - [x] episodes, family collapse with localization, lineage and same-source clusters
    in a scope, time-overlapping neighbours listed but not merged (`control/events.py`).
    Episodes use the first enabled alerting block's quorum without the consecutive
    rule (open question 2), plus no-data streaks.
  - [x] `list_anomaly_events` / `get_anomaly_event` in MCP and `/api/v1`. A listing
    keeps only events where a member alerted, because a smoke on a noisy demo metric
    gave 150 unalerted one-point blips in 30 days. `include_unalerted` brings them
    back, and they always join the grouping.
  - [x] an events view in the web: a **Metrics | Events** switch in the `dtk ui` /
    `dtk serve` page (the same bundle; `GET /api/events` locally, `/api/v1/…/events`
    on the platform), expandable rows, links to neighbours' events, `?view=events`;
  - [x] a report line on each metric that was part of an event: a "Part of anomaly
    events" list in the report `dtk ui` and `dtk serve` show (events the metric
    shared with another metric, where a member alerted; a row zooms the chart).
    `dtk run --report` sees one metric at a time, so it doesn't compute them;
  - [x] `correlation.scope_tags`: a metric is in the scope of each listed tag it
    carries, else in one "rest" scope. Same-source relations, the shared-dimension
    rule and `also_anomalous` work within a scope; **declared lineage crosses
    scopes** (it is a statement, not an inference). Unset: one scope, as before.
- [x] **Phase 3 — Learned links.** Split in two releases. ✅ 2026-12-03
  - [x] **3a · `dtk correlate`, `_dtk_metric_links`, `co_anomaly` edges.** ✅ 2026-12-03 (v0.75.0). Design as
    built (it refines section 3):
    - **The unit** is an anomaly episode of the events read (quorum of the first
      enabled alerting block, one gap bridged) that lasts at least that block's
      `consecutive_anomalies` points — about what alerts, as in the phase 0 audit,
      without the one-point blips a noisy metric makes by the hundred. No-data
      episodes don't teach links: an outage co-occurs with everything on one
      database, which is infrastructure, not product behaviour.
    - **The test**, per ordered pair A → B in one scope with no lineage relation:
      the share of A's episodes that a B episode overlaps (± 2 points), against
      200 circular shifts of B's coverage by one day to (window − one day), on a
      grid of the finer of the two intervals. Kept when A has ≥ 5 episodes,
      p < 0.01 and lift ≥ 2 (the phase 0 constants). The lag is the median of
      B's onset minus A's over the overlapping pairs. The RNG is seeded from the
      pair, so a rerun on the same data gives the same links.
    - **Never inside a family** (pairs with a `lineage` relation are skipped), and
      never across scopes. Same-source pairs are learned: they already join
      events, and the link adds evidence and the lag.
    - **`dtk correlate [--window 30d] [--dry-run] [--json] [--profile]`** learns
      over the whole project's enabled metrics and **replaces** the table's rows
      (a link that stopped holding disappears). Exit 0 / 1 / 2. No pipeline lock: it
      reads the stored state and writes only its own table.
    - **`_dtk_metric_links`** (`metric_name` → `linked_metric`, share, lift,
      p-value, episodes, lag, the learning window, `created_at`) is created only by
      `dtk correlate`, never by `ensure_tables()`. `dtk clean` removes rows for a
      purged metric on either side.
    - **Reads.** `get_related_metrics` gains `learned` (both directions, with the
      evidence; empty without the table). Events use a learned link as a
      `co_anomaly` edge only under the project's `correlation.learned_links: true`
      (default off); lineage and same-source still win when they hold.
    - **Checked against the phase 0 prototype** (`benchmarks/correlation_audit.py`
      `learn_links`, 8 seeds, the audit's alerts as episodes): 279 links against
      283, 268 shared (Jaccard 0.91). Every disagreement is a boundary case (few
      episodes, p near 0.01 under a different RNG and shift range). There are 0
      structural links on either side, and cross-measure recall is equal or
      higher on 8 of 8 seeds.
  - [x] **3b · the "looks derived" lint and the `dtk lineage check` gate.** ✅ 2026-12-03
    (v0.76.0). Design as built:
    - **The pairs:** enabled metrics in a common scope, with no lineage relation, on
      the same interval (a derived metric shares its source's grid), not listed under
      the project's `correlation.independent`, with ≥ 100 common points over the
      window.
    - **The flags**, the phase 0 audit's: `contained` (the smaller ≤ the larger at
      ≥ 99 % of points, share spread ≤ 5 % of the median share) or `moves_together`
      (seasonal residuals — against the same hour of day over the trailing week —
      correlating ≥ 0.95). On the audit's 8 synthetic products the lint flags exactly
      the prototype's 9 pairs (8 structural, 1 not).
    - **`dtk lineage check [--window 30d] [--profile] [--json]`** runs the static
      check, then the lint over a read-only handle. Exit 1 on a lineage error or a
      flag, 0 when clean; no stored state skips the lint. `dtk lineage` became a
      group, with its listing unchanged.
    - **Confirming** a pair is `correlation.independent: [[a, b]]`; an entry naming
      an undefined metric is reported as stale.
    - **Reads:** `get_related_metrics.looks_derived` (30 days, that metric's pairs,
      role `part` / `whole` / `moves_together`). The `dtk ui` web view doesn't show it
      yet.
- [x] **Phase 4 — Alert grouping** ✅ 2026-12-10 (opt-in; design in section 4, agreed 2026-12-03).
  - [x] **4a · grouping within one run.** ✅ 2026-12-03 (v0.77.0). Design as built:
    - `correlation.alert_grouping` + the metric-level `alert_grouping: false`;
      `plan_alert_groups` groups a metric with declared lineage when another member of
      its family runs too (`detectkit/alerting/grouping/`).
    - The alert step decides as before; `_queue_for_grouping` hands a grouped
      anomaly alert or recovery to the run's `AlertGroupBuffer`, which `dtk run`
      flushes in `_run_impl`'s `finally` (after the last metric, also after an abort).
    - One message per (kind, family, channel): lead by rank (total, shallower slice,
      ratio), then severity, then name. The others ride as `AlertData.group` and
      every renderer draws "Also alerting" / "Also recovered" only when it is set;
      the webhook `json` format adds `group`, `alertmanager` sends each member as its
      own alert.
    - State is stamped at flush through `mark_alert_sent` / `mark_recovery_sent`, only
      for delivered members. `--json` adds `alerts_folded` / `alert_groups` with
      grouping on.
    - Locked by tests: grouping on but no lineage posts byte-identically to grouping
      off. No new table.
    - Found on the way, not part of the phase: the cooldown resets on a run that sees
      no fresh detections (issue #200), with or without grouping.
  - [x] **4b · incidents across runs.** ✅ 2026-12-10 (v0.78.0), as designed below. `_dtk_incident_state` (created only with
    grouping on), joining within the open incident or `window` after it resolved,
    follow-up messages, silent member recoveries and one incident recovery, `max_open`
    expiry, the per-family `_dtk_tasks` lock, `dtk clean` pruning.
    Design delta (2026-12-10), the details section 4 left open:
    - **Who goes through the buffer.** A metric with `lineage`, not opted out, whose
      family has another such *enabled* metric **in the project** (4a counted the
      run). A `--select` of one slice must still join its family's open incident. A
      member firing alone with no incident open still gets its own message unchanged
      (a group of one), so only the moment its state is stamped moves to the flush.
    - **Table.** `incident_id` (uuid hex, the key), `family`, `channel`,
      `lead_metric`, `status` (`open` / `resolved` / `expired`), `opened_at`,
      `last_activity_at`, `closed_at`, `members_json`
      (`{metric: {first_alert, last_alert, recovered_at, notify_on_recovery}}`),
      `updated_at` (version; last-writer-wins on every backend). Created by `dtk run`
      when grouping is on and the alert step runs, never by `ensure_tables()`.
    - **Per (family, channel) at flush**, under the family lock: read the latest
      incident; an `open` one idle for `max_open` is written `expired` first (lazy
      expiry, no message). Then:
      - alerts, no live incident → today's 4a message; on delivery the incident
        opens with the message's lead as `lead_metric`;
      - alerts, an `open` incident or one `resolved` less than `window` ago → one
        **follow-up**: the best-ranked new member leads, the others are listed, and
        the section title names the incident ("Joins the open total incident led by
        total, since 2026-12-10 14:10 UTC"; "Reopens …" for a resolved one);
      - recoveries of members of an `open` incident → stamped silently; when every
        member has recovered (and nobody fired this run) one **incident recovery**
        goes out if the incident lead's block set `notify_on_recovery`, titled
        "Incident resolved · lasted 2h 10m · 4 metrics"; delivered → `resolved`;
        a failed delivery writes nothing, so the next run retries;
      - recoveries with no open incident → 4a (only blocks with `notify_on_recovery`
        send; a block without it is dropped and stamps nothing).
    - **Rendering.** `AlertData.incident_note` (unset by default) replaces the
      section title; every renderer draws the section when `group` **or**
      `incident_note` is set. Without incident state nothing renders differently.
    - **Lock.** `_dtk_tasks` row `metric_name = detector_id = incident:<family>`,
      `process_type = alert_grouping`, self-healing like the pipeline lock. Held:
      retry ~5 s, then flush anyway (delivery stays at-least-once). `dtk clean
      --orphaned-metrics` ignores these rows.
    - **`dtk clean`** purging a metric drops it from every incident's members and
      deletes an incident left with none.
    - **`--json`**: each `alert_groups` entry gains `incident_id` and `incident`
      (`opened` / `follow_up` / `resolved`); a run summary `incidents` list adds the
      silent events (`member_recovered`, `expired`).
  - [x] **4c · reads.** ✅ 2026-12-10 (v0.79.0). Shipped as `list_alert_groups` /
    `get_alert_group` (not `*_incident*`: `get_incidents` already means the `dtk tune`
    labels) in `control/alert_groups.py`, on stdio MCP, hosted MCP and
    `/api/v1/projects/{p}/alert-groups[/{id}]`. An anomaly event delivered as a group
    carries `alert_groups` (ids; absent otherwise), and the `dtk ui` Events view marks
    it "✉ one alert group".
- [x] **Phase 5 — The web views** ✅ 2026-12-11 (v0.86.0). Added after the RFC shipped:
  the reads existed, but the web showed only the Events list, so the structure and the
  grouped alerts were visible to agents and not to people. Three additions, on `dtk ui`
  and the platform `/ui` alike, read-only:
  - a **Groups** view over `list_alert_groups` (open / closed, lead, family, the
    member timeline);
  - a **Families** view over a new project-level read, `get_metric_relations`
    (`control/relations_map.py`, `…/relations`): declared families, tables shared by
    two or more metrics, learned links, and, on a button, the 30-day "looks derived"
    pairs, so the automatic findings sit next to the declared ones and a person can
    confirm them as lineage;
  - a **Related** strip in a metric's detail over `get_related_metrics`.

  No MCP tool was added: `get_related_metrics` and `dtk lineage check` already give an
  agent the same answers.

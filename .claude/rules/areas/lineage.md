---
paths:
  - "detectkit/config/lineage.py"
  - "detectkit/control/relations.py"
  - "detectkit/control/events.py"
  - "detectkit/control/links.py"
  - "detectkit/control/derived.py"
  - "detectkit/alerting/grouping/**"
  - "detectkit/semantic/sources.py"
  - "detectkit/cli/commands/lineage.py"
  - "detectkit/cli/commands/correlate.py"
  - "website/src/scripts/ui/events.ts"
  - "tests/unit/test_correlation*"
  - "tests/unit/test_learned*"
  - "tests/unit/test_looks*"
  - "tests/unit/test_anomaly*"
  - "docs/rfcs/0002-*.md"
---

# Architecture — metric lineage and correlation

> Part of the contributor context, split out of the always-loaded core [architecture.md](../architecture.md). Claude Code loads this file when a session touches a matching path (`paths:` above). Facts about this area land **here**, never in the core. Keep it under 40 000 characters (`wc -m`).

## Metric lineage (RFC 0002)

**What it is.** A metric may declare `lineage: {measure, slice}` or
`lineage: {ratio: {numerator, denominator}}` (`config/lineage.py`, `LineageConfig`
on `MetricConfig`).
- Metrics sharing a `measure` are a **family**. `slice: {}` is the total, a slice
  whose filter contains another's is its child, and slices that don't contain each
  other are siblings.
- A ratio joins its numerator's and denominator's families.
- **Declared, never inferred.** A minor slice correlates with its total no more than
  different measures do (Case C-003; the correlation audit in `benchmarks/`).
- **Metadata.** Lineage is not hashed into any id and never read by load / detect /
  alert.

**Validation.** `check_lineage` runs wherever metrics are loaded
(`select_metrics`, `validate_project_metrics`) over the loaded set:
- a duplicate `measure` + `slice` is an error;
- a slice key or value spelled two ways in a family (case, `_`, `-` ignored) is an
  error;
- under the project's `lineage: required` (read leniently by `lineage_required`),
  a missing block is an error.

**The whole-project gate.** `dtk lineage [--json]` (`cli/commands/lineage.py`)
validates every metric and prints the families. Exit 0 / 1 / 2.

**Reads.**
- `get_metric` / `list_metrics` return `lineage`.
- The 11th read tool, `get_related_metrics` (`control/queries.py`; MCP stdio +
  hosted + `/api/v1/…/related`), returns:
  - the `structural` relations (`structural_relations`: total / parent / slice /
    sibling / ratio / part);
  - the metrics that read the same SQL tables (`same_source`).
- Tables come from `semantic/sources.py`:
  - sqlglot, imported lazily;
  - Jinja is neutralized first;
  - the dialect comes from the resolved source profile's type;
  - an error leaves the tables unknown, never guessed.
- A table read by more than half the scope (and at least 3 metrics) is a shared
  dimension, such as a calendar grid: it shows in `shared_tables` and never
  relates metrics.
- The source and pair logic lives in `control/relations.py`
  (`source_index`, `relation_pairs`), shared with the anomaly events.

**Anomaly events (RFC 0002 phase 2).** `control/events.py`, read through
`list_anomaly_events` / `get_anomaly_event`:
- **Episodes.** `metric_episodes` builds them per metric from the current-config
  detections over the window. An episode is a run where **any** enabled alerting
  block's quorum (`min_detectors` + `direction`, over that block's detector scope)
  holds — not only the first block's, so an alert from a looser second block lands in
  an episode (v0.93.2; before, it was invisible to events) — with one missing grid point
  bridged. Missing values give `no_data` streaks.
- **Episode fields:**
  - `deviation`: the median of (value − band center) / |center|;
  - `abs_deviation`: the sum of (value − band center);
  - `alerted`: whether a replayed alert falls inside the episode;
  - `open`: whether it runs to the window's end.
- **Events.** `build_events` joins overlapping episodes (± 2 points) **only** along a
  `relation_pairs` edge: lineage or same source. Time overlap alone never merges; it
  is listed in `also_anomalous`, with the neighbour's own event id.
- **Headline:** the family total when it's in the event, else the largest
  `|deviation|`. A slice member gets `share_of_headline_deviation`.
- **Ids** hash the start plus the members, so they are stable for a given window.
- **Listing** keeps only events with an alerted member unless `include_unalerted`.
- Pure and DB-free past the loader, like the alert replay. No state, no writes.
- **Batched reads (v0.102.0).** For a window with a start and two or more metrics,
  `_event_episodes` reads the whole project in three queries
  (`_batched_window_reads`: `get_last_datapoint_timestamps`, `load_datapoint_values`,
  `load_detections_many` over the union of the current configs' detector ids, then each
  metric's own ids and `[start, end + interval)` picked in Python) instead of 2–3 per
  metric; the answer is identical (test-locked against the per-metric path). On a remote
  ClickHouse state of 14 metrics: 6.2 s → 1.7 s for 7 days, 7.6 s → 3.4 s for 21 days.
  `all` (a per-metric lookback) keeps the per-metric path.
- **Read in parts (v0.104.5).** `_read_chunks` splits the scan so that each
  `_batched_window_reads` holds about `_SCAN_MAX_ROWS` (50 000) estimated rows (range /
  interval × detectors), and `_chunk_episodes` is its own function so a part's rows are
  freed before the next read. One read for everything took 1 GB at 47 metrics × 90 days
  (what a warm `30d` computes) and OOM-killed a 768 MiB pod in a loop. The project lock
  is released between parts. `_derived_series` uses the same split.
- **Cached (v0.103.0).** `_anomaly_events` keeps each scan 60 s keyed by (handle id,
  the config objects' ids, window, selector) — an edit replaces a config object, so it
  misses; `clear_events_cache()` resets it (an autouse fixture in
  `tests/unit/conftest.py`). The derived lint's series (`_derived_series`, values-only
  `_batched_window_reads(with_detections=False)`) are kept 300 s. A manager without the
  batched reads (a test stub) falls back to per-metric reads.
- **The web view.** `website/src/scripts/ui/incidents.ts` renders the **Incidents**
  place of the `dtk ui` bundle (`?view=incidents`; the old `events` / `groups` names
  map to it). It reads `GET /api/events` + `/api/event/<id>` and joins
  `/api/alert-groups` for the *Sent* column (`/api/v1/…` on the platform). One ISO
  contract, no ms adapter, read-only in both modes. The list carries each member's
  `direction` + `deviation` and `unalerted_hidden` (the blips left out), so the page
  needs no detail fetch to draw a row. An **open** event matches an alert group up to
  now (`_mark_groups`): the run that alerts comes after its last point.
- **The report line.** `queries.metric_report_events` picks the events a metric took
  part in with another metric (a member, or an `also_anomalous` neighbour) where some
  member alerted, in ms for the report payload. `metric_report_html` adds them as the
  optional `events` field, so the `dtk ui` detail overlay and `/api/v1/…/report` show
  a "Part of anomaly events" list above the alerts; a row zooms the chart to the
  event. A failure there never fails the report. `build_report_payload` stays
  project-free, so `dtk run --report` has no events and is unchanged.
- **Scopes.** `correlation.scope_tags` (project, `ProjectCorrelationConfig`) splits
  the project: a metric is in the scope of each listed tag it carries, else in one
  "rest" scope. `relations.scope_source_indexes` parses every metric's SQL once and
  builds a `SourceIndex` per scope, so same-source pairs and shared dimensions are
  judged within a scope (`relation_pairs`, `get_related_metrics`); `build_events`
  takes a `same_scope` predicate that limits `also_anomalous`. Declared lineage
  crosses scopes. Without `scope_tags` there is one scope and every output is as
  before.

**Learned links (RFC 0002 phase 3a).** `control/links.py` (`learn_links`, pure numpy)
learns directional co-anomaly links A → B:
- **The unit.** Alert-like anomaly episodes from the events read (at least the shortest
  enabled block's `consecutive_anomalies` points). No-data episodes never count.
- **The test.** The share of A's episodes a B episode overlaps (± the events'
  tolerance), on the finer of the two grids over the span both cover. The null is 200
  circular shifts of B's coverage (one day to span − one day), vectorized through a
  doubled cumsum, with the RNG seeded from the pair. Kept: ≥ 5 episodes, p < 0.01,
  lift ≥ 2. Lineage pairs and pairs in no common scope are skipped.
- **The command.** `queries.learn_project_links` feeds it from `_event_episodes`
  (which now also reports each metric's span). `dtk correlate`
  (`cli/commands/correlate.py`) **replaces** `_dtk_metric_links`. The `_links.py`
  mixin creates the table only on demand (`ensure_links_table`), never via
  `ensure_tables()`, and every reader treats a missing table as no links.
- **Reads.** `get_related_metrics` returns `learned` (both directions).
  `relations.relation_pairs` adds `co_anomaly` pairs (strongest lift per pair) only
  under `correlation.learned_links`, and same-source then lineage override them.
- **Clean.** `dtk clean` purges links naming an orphan on either side.

**The web views (RFC 0002 v0.86.0, reshaped by RFC 0004 phase 2a v0.96.0).** `dtk ui`
and the platform `/ui` show the correlation work as two places, **Incidents** (events
and alert groups merged, above) and **Relations**, plus a strip in the detail:
- **Relations** (`ui/relations.ts`; tabs Families · Same table · Broke together · Not
  connected, `?tab=`) over `control/relations_map.get_metric_relations`
  (`GET /api/relations?derived=` locally, `/api/v1/…/relations` on the platform; no MCP
  tool): `families` (`build_families`, members coarse → fine, ratios), `unattached`,
  `same_source` (non-shared tables read by ≥ 2 metrics, from `scope_source_indexes`),
  `shared_tables`, `learned` (`load_metric_links`, both sides in scope),
  `learned_links_used`, `alert_grouping` (the block is set), `independent`, and
  `looks_derived` — `null` unless `derived` (the 30-day `lint_project_derived` reads
  every series, so the page runs it on a button; a finding renders as a dashed row in
  the family whose member it looks like a slice of, one row per metric, else under Not
  connected). The Yes/No effect chips under the tabs read `alert_grouping` and
  `learned_links_used`. The page hides a table whose readers are all one family.
  "Not connected" = no lineage, no counted shared table, no learned link. Metrics carry
  the overview's health status.
- **Related strip** (`detail.ts`, `DetailCallbacks.loadRelated`) over
  `get_related_metrics` (`GET /api/related/<m>` locally): structural relations, same
  table, learned links, looks-derived, as chips that open the other metric. A failure
  hides the strip.

**Alert-group reads (RFC 0002 phase 4c).** `control/alert_groups.py`:
`list_alert_groups(window, status, family, limit)` / `get_alert_group(group_id)` over
`_dtk_incident_state` (the 4b incidents; named "alert group" because `get_incidents`
is the `dtk tune` labels). Scope: a group shows only if a member is in the handle's
scope, out-of-scope members are only counted (`members_out_of_scope`). Window filters
on `last_activity_at`. Wired as tools 14 and 15 (stdio + hosted MCP) and
`/api/v1/…/alert-groups[/{id}]`. The events read marks an event with `alert_groups`
(ids of groups sharing a member and overlapping it in time, `groups_for_event`) —
only when non-empty, so an output without grouping is unchanged; `events.ts` shows
"✉ one alert group" in the row.

**The "looks derived" lint (RFC 0002 phase 3b).** `control/derived.py` (pure numpy) is
the net under "lineage is declared, never inferred":
- **The pairs.** `queries.lint_project_derived` loads each enabled metric's stored
  series over the window and compares the pairs in a common scope, with no lineage
  relation, on the same interval and not listed in `correlation.independent` (*only*
  narrows it to one metric's pairs).
- **The flags.** `contained`: the smaller ≤ the larger at ≥ 99 % of points with a
  share spread (MAD / median) ≤ 5 %, and only when the larger one moves (its MAD ≥ 5 %
  of its median, `MIN_LEVEL_VARIATION`: flat counts kept any share stable, Case C-004).
  `moves_together`: the seasonal residuals (value
  over the trailing week's same-hour median − 1; weekday over four weeks for daily
  metrics; a sliding-window median per key) correlate ≥ 0.95. At least 100 common
  points. The phase 0 audit's thresholds; same flags as its prototype on 8 seeds.
- **The doors.** `dtk lineage` is a click group (no subcommand = the old listing);
  `dtk lineage check` (`cli/commands/lineage.py:run_lineage_check`) adds the lint over a
  read-only `load_project` handle and exits 1 on a flag; no state → the lint is
  skipped, not failed. `get_related_metrics` returns `looks_derived` (30 days, roles
  `part` / `whole` / `moves_together`).

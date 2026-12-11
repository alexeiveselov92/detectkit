---
summary: "A metric YAML: the query and its Jinja variables, interval, loading and backfill, seasonality, lineage, enabled, and the other metric fields."
---

# detectkit — Metric configuration (`metrics/*.yml`)

One YAML file per metric. Files may be nested under `metrics/`. The metric is
identified by its `name` field (unique across the project), not the filename —
keep them in sync. Detectors are covered in {{guide:detectors}}, alerting in
{{guide:alerting}}.

## Anatomy

```yaml
name: api_response_time        # required, unique across the project
description: API p95 latency   # optional, shown in alerts
profile: prod                  # optional, overrides project default_profile
source_profile: warehouse      # optional — hybrid mode: source-DB profile for THIS metric's SQL (see below)
enabled: true                  # optional, false → whole metric skipped (see "Turning a metric off")
tags: [critical, api]          # optional, used by `--select tag:<t>`
ai_context:                    # optional — OSI-compatible grounding (descriptive only)
  instructions: "p95 API latency, ms; user-facing"
  synonyms: ["api latency", "response time"]

interval: 5min                 # required — point spacing on the time grid

# --- data source: exactly one of query / query_file ---
query: |
  SELECT
    timestamp,
    AVG(response_time_ms) AS value
  FROM api_logs
  WHERE timestamp >= '{{ dtk_start_time }}'
    AND timestamp <  '{{ dtk_end_time }}'
  GROUP BY timestamp
  ORDER BY timestamp
# query_file: sql/api_response_time.sql   # alternative (path under sql_dir)

query_columns:                 # optional — map query columns to internal names
  timestamp: timestamp         # default: "timestamp"
  metric: value                # default: "value"
  seasonality: [hour_of_day]   # optional — query-provided seasonality columns

loading_start_time: "2024-01-01 00:00:00"   # optional — initial load start (UTC)
loading_batch_size: 2160       # optional — points per load batch
loading_delay: "10min"         # optional — data-maturity delay (see below)

seasonality_columns: [hour, day_of_week]    # optional — auto-extracted features

detectors:                     # required — see the detectors guide
  - type: mad
    params:
      threshold: 3.0
      window_size: 288

alerting:                      # optional — see the alerting guide
  enabled: true
  channels: [mattermost_ops]
  consecutive_anomalies: 3
  alert_cooldown: "30min"
  dashboard_url: https://grafana.ops/d/api-errors   # optional; clickable in every alert

tables:                        # optional — per-metric internal table overrides
  datapoints: _dtk_datapoints_api
  detections: _dtk_detections_api

false_alert_budget: 0.3        # optional — `dtk tune` target false-alert rate (0,1]; overrides project

lineage:                       # optional — what the metric counts (metadata, never in any id)
  measure: api_requests        #   the measure, independent of slicing
  slice: {status: error}       #   the part of it this metric is ({} = the total)
# or: lineage: {ratio: {numerator: api_errors, denominator: api_requests}}
```

`lineage` declares the metric's **structure**. Metrics sharing a `measure` form a
family (the total, its slices, the ratios built on it), and a slice moves with its
total **by construction**, so their alerts are one event, never independent evidence.
It is declared, never guessed: a minor slice correlates with its total no more than
genuinely different metrics do. Project load refuses two metrics with the same
`measure` + `slice` and a slice key or value spelled two ways in a family. With the
project's `lineage: required`, it refuses a metric without the block, which is the
guarantee for generated metrics. `dtk lineage` checks the whole project and prints
the families. The MCP tool `get_related_metrics` returns a metric's family plus the
metrics reading the same source table. Metadata only: no id changes, and the pipeline
never reads it. When the user generates metrics in bulk, write `lineage` on each one.
On a big project, the project-level `correlation: {scope_tags: [product_a, ...]}`
splits same-source relations and event neighbours into scopes: a metric belongs to the
scope of each listed tag in its `tags` (none listed = one shared "rest" scope).
Declared `lineage` crosses scopes. Metadata only. `correlation.learned_links: true`
(default false) lets links learned by `dtk correlate` join anomaly events as
`co_anomaly` edges; off, they are only shown by `get_related_metrics`.
`dtk lineage check` adds a read-only lint of the stored series: it flags undeclared
pairs (same scope and interval) that look like a slice or move together; declare
`lineage`, or after checking list the pair under `correlation: {independent: [[a, b]]}`
in `detectkit_project.yml`. `get_related_metrics` shows the same as `looks_derived`.
Gate onboarding on `dtk lineage check`.
Metric-level `alert_grouping: false` keeps a metric out of the project's opt-in
`correlation.alert_grouping` message folding (see {{guide:alerting}}); default true.

`false_alert_budget` is a per-metric **target false-alert rate** (a fraction in
`(0, 1]`) the `dtk tune` cockpit gently flags when exceeded. It overrides the
project-wide default; unset → project, then a built-in `0.5`. Tuning-only — it never
affects the load/detect/alert pipeline.

`source_profile` is **hybrid mode** for this one metric: the `profiles.yml`
profile whose database runs *this metric's* SQL query, while `_dtk_*` state
(datapoints, detections, task locks, alert state) stays in the active
**state** profile — the one `dtk run` is already connected to for everything
else. Overrides the project-wide `source_profile` ({{guide:project}}); resolves
**metric → project → unset** (unset on both = today's behavior — one profile
for everything). Not the same field as `profile` above (`profile` is dead —
not applied at runtime by `dtk run`; `source_profile` is live). Only the
metric's **load** step ever connects to it — detect/alert and every other
command don't — though every `dtk run` fail-fast validates the resolved name
up front regardless of `--steps` (a typo exits 1 before any pipeline work).
The `source_profile` may point at a **source-only** warehouse profile such as
`snowflake`, `bigquery` or `trino` (usable *only* as a source, never for `_dtk_*` state
— see {{guide:project}}), which is exactly the case hybrid mode is built for.
See the [Hybrid Mode guide](https://dtk.pipelab.dev/guides/hybrid-mode/).

`ai_context` is **OSI-compatible grounding** you can add to any metric with **no
OSI model needed** — the metric's business meaning (`instructions`), alternative
names (`synonyms`) and example values (`examples`), mirroring the
[Open Semantic Interchange](https://github.com/open-semantic-interchange/OSI)
`ai_context` shape so a metric's meaning is portable to/from an OSI semantic model.
Accepts a bare string (→ `instructions`) or the full mapping. It is **purely
descriptive**: it never affects load/detect/alert or the detector id, and it does
**not** change any default-rendered alert. The `synonyms` are exposed to alert
templates as the **opt-in** `{synonyms}` / `{synonyms_line}` variables (a custom
`template` can add an "Also known as: …" line), and the whole block is carried in
the `dtk tune` cockpit payload as read-only grounding. Omit it and everything
renders as before.

## `interval` (required)

Point spacing. String (`"30s"`, `"1min"`, `"5min"`, `"10min"`, `"1hour"`,
`"2hours"`, `"1day"`, `"7days"`) or integer seconds (`60`, `600`, `3600`). The
load step gap-fills this grid; the alert step's "consecutive" logic uses it for
grid adjacency.

## Query and template variables

Provide **either** `query` (inline) **or** `query_file` (path under `sql_dir`),
never both. detectkit renders these Jinja2 variables per load batch:

- `{{ dtk_start_time }}` — batch start, inclusive, `'YYYY-MM-DD HH:MM:SS'`.
- `{{ dtk_end_time }}` — batch end, exclusive, same format.
- `{{ interval_seconds }}` — the interval in seconds.

**The query MUST constrain its time range** with
`timestamp >= '{{ dtk_start_time }}' AND timestamp < '{{ dtk_end_time }}'` —
otherwise incremental and batched loading break. The rendered values are plain
datetime strings, so quote them in SQL.

The query must return a **timestamp** column and a numeric **value** column
(default names `timestamp` / `value`; remap via `query_columns`). It may also
return seasonality columns (declare them in `query_columns.seasonality`).

Returned timestamps must already be **bucketed to the interval grid**
(`toStartOfInterval` / `time_bucket` / `date_trunc`) — gap filling maps rows
onto the grid by exact match, and the grid's phase comes from
`loading_start_time`. A batch that returns rows on a different phase (e.g.
`:28` past the hour vs a grid phased at `:00`) can land 100% off-grid and
load as silently all-`NULL`; detectkit logs a one-time warning naming both
phases when that happens.

## Seasonality features

Two ways to provide seasonality keys that detectors group by:

1. **Auto-extracted** from the timestamp via `seasonality_columns`. Allowed
   built-in names: `hour` (0–23), `day_of_week` (0=Mon…6=Sun), `day_of_month`
   (1–31), `month` (1–12), `is_weekend`, `is_holiday` (always false — no
   calendar yet).
2. **Query-provided** custom columns (e.g. `hour_of_day`), declared in
   `query_columns.seasonality`. These take precedence over `seasonality_columns`.

A detector references these names in `seasonality_components` (see
{{guide:detectors}}). Built-in `seasonality_columns` only accepts the names above;
custom names must come from the query. `dtk autotune` searches subsets of these
columns and bakes the best grouping into the tuned config (see {{guide:autotune}}).

## Initial load and batching

- `loading_start_time` (UTC `"YYYY-MM-DD HH:MM:SS"`) sets where the **first**
  load begins, used only when the metric has no datapoints yet. If it is unset
  **and** no `--from` is passed, the initial load errors — detectkit will not
  guess where your data starts. Once data exists, runs resume from the last
  saved timestamp and this is ignored.
- `loading_batch_size` is the number of points loaded per batch (rule of thumb:
  7–30 days of points). E.g. 10-min interval → `2160` ≈ 15 days.
- `loading_delay` (duration string or seconds) withholds the newest interval
  until `now >= interval_end + loading_delay`, so a source that finishes
  writing *after* the interval closes (a dbt model, say) never gets a
  partial bucket persisted forever (load only resumes forward). The no-data
  alert expectation shifts back in lockstep. Resolves **metric → project →
  0** ({{guide:project}}); `loading_delay: 0` on the metric opts out of a
  project-wide default. Only affects the implicit "now" bound — an explicit
  `--to` bypasses it. Trade-off: every second of delay adds the same to
  real-outage detection time, and it reduces but doesn't eliminate the race
  (repair a bucket that slipped through with `dtk run --from <date>`).

## Turning a metric off

Three switches, from broadest to narrowest — pick by what you want to stop:

| Want to stop | Set | Effect |
|---|---|---|
| Everything | `enabled: false` (metric top level) | `dtk run` skips the metric: no load, no detect, no alert, no pipeline lock. `dtk autotune` skips it too. |
| Only notifications | `alerting.enabled: false` | Load + detect keep running (history stays continuous); nothing is sent. |
| Notifications, temporarily | `alerting.suppress_until: "2026-09-01"` | Same, until the deadline passes. |
| Only automatic tuning | `autotune.enabled: false` | Metric stays fully live; `dtk autotune` refuses it. |

`enabled: false` is visible, not silent — `dtk run` prints
`• <metric>: disabled in config (enabled: false) — skipped`, `dtk run --json`
reports the metric with `"status": "skipped"` and counts it in `totals.skipped`,
and the exit code stays **0** (a config choice is not a failure; a run whose every
selected metric is disabled still exits 0).

A disabled metric is **not** deleted: its stored history is untouched and
`dtk clean --orphaned-metrics` leaves it alone (it is still defined in YAML).
`dtk tune`, `dtk ui` (dimmed, sorted last) and `dtk mcp` still see it — that's how
you inspect a metric you just turned off before deciding to fix or delete it. Its
`_dtk_metrics` registry row is still refreshed, so that table's `enabled` column
tracks the YAML.

Prefer `enabled: false` over deleting the file when you may want the metric back:
deleting orphans every `_dtk_*` row under that name.

## Editing a metric that already has data

- **Changing the `query`** changes what's loaded but not the stored history;
  use `dtk run --select <m> --full-refresh` to reload.
- **Changing a detector parameter** (or `seasonality_components`) creates a new
  `detector_id` and recomputes that detector's detections; the old rows are
  orphaned in `_dtk_detections`. **Changing/removing an alerting block** orphans
  its `_dtk_alert_states` row. Prune both with `dtk clean --select <m>`
  (preview, then `--execute`) — or, from `dtk ui`, the metric's detail view's
  **Clean stale** button.
- **Renaming/deleting a metric** orphans all its rows under the old name; purge
  with `dtk clean --orphaned-metrics`.
- Datapoints are keyed only by `(metric, timestamp)` — a parameter edit never
  orphans them.

## Per-metric table overrides

`tables.datapoints` / `tables.detections` can point a metric at dedicated tables
(e.g. to isolate a critical metric or apply different retention). The `tasks`
table is shared and cannot be overridden.

## Minimal valid example

```yaml
name: api_errors
interval: 1min
query: |
  SELECT timestamp, error_count AS value
  FROM logs
  WHERE timestamp >= '{{ dtk_start_time }}'
    AND timestamp <  '{{ dtk_end_time }}'
  ORDER BY timestamp
detectors:
  - type: manual_bounds
    params:
      upper_bound: 10
alerting:
  enabled: true
  channels: [slack_critical]
  consecutive_anomalies: 1
```

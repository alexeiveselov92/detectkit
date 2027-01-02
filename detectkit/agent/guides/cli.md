---
summary: "Every dtk command and flag: run, autotune, tune, ui, mcp, serve, clean, unlock, lineage, correlate, osi; selectors, backfills, locks, exit codes."
---

# detectkit — CLI (`dtk`)

Run all commands from a project directory (the one containing
`detectkit_project.yml`). `dtk --help` and `dtk <command> --help` always work.

## Commands

| Command | Purpose |
|---|---|
| `dtk init <name>` | Scaffold a new project directory |
| `dtk run --select <sel>` | Run the load → detect → alert pipeline |
| `dtk autotune --select <sel>` | Auto-configure a metric's detector (see {{guide:autotune}}) |
| `dtk tune --select <sel>` | Interactively tune a detector on real data, write it back in place |
| `dtk ui` | Four places: **Overview** (every metric's live status), **Incidents** (what broke together, grouped by `lineage` family and shared source table, with what was sent), **Relations** (families, shared tables, learned links, "looks derived" pairs) and **Activity** (jobs, and the audit log on `dtk serve`) + browser pipeline control panel + create/edit/delete metric YAMLs + per-metric Clean stale |
| `dtk test-alert <metric>` | Send a mock alert to the metric's channels |
| `dtk unlock --select <sel>` | Clear a stuck pipeline lock |
| `dtk clean --select <sel>` | Prune internal data that no longer matches the config |
| `dtk lineage [--json]` | Show the metric families (declared `lineage`) and validate them over the whole project; exit 1 on an error — the gate for generated metrics |
| `dtk lineage check [--window 7d\|30d\|90d\|all] [--profile P] [--json]` | `dtk lineage` plus a read-only lint of stored series: flags undeclared pairs (same scope and interval, not under `correlation.independent`) that look derived (one <= a non-flat other at 99% of points with a stable share, or seasonal residuals correlating >= 0.95). A net, not a guarantee. Fix by declaring `lineage` or listing the pair in `correlation: {independent: [[a, b]]}`. Exit 1 on a lineage error, flagged pair or DB failure; gate onboarding on it |
| `dtk correlate [--window 7d\|30d\|90d\|all] [--dry-run] [--json]` | Learn co-anomaly links (metrics in a shared scope but not one lineage family that break together more than chance) into `_dtk_metric_links`; replaces the table each run, no pipeline lock; run it on a schedule after `dtk run`; exit 1 on failure |
| `dtk osi import <model>` | Scaffold a native metric from an OSI semantic-model metric (see "OSI interop") |
| `dtk osi export` | Publish metrics into an OSI fragment (config in `custom_extensions[detectkit]`) |
| `dtk mcp` | Serve a **read-only** MCP server for an AI assistant (metrics, data, alerts, autotune history — no writes) |
| `dtk serve` | Hosted platform: the same read-only MCP tools over HTTP for a team, across several projects, behind an MCP gateway — plus the same reads as a JSON API at `/api/v1` and a read-only web app at `/ui` |
| `dtk --version` | Show installed detectkit version |

## Selectors (`--select` / `-s`)

Used by `run`, `unlock`, and `clean` (drift mode). Three forms:

- **Metric name** — `--select cpu_usage`. Resolves to `metrics/cpu_usage.yml` at
  the root, then falls back to a recursive search by the YAML `name:` field in any
  subdirectory. Do **not** add `.yml` (it is appended). This matches the metric by
  **name**, and every operation is keyed by that `name` inside the YAML.
- **Path / glob** — `--select "metrics/critical/*.yml"`, `--select "api_*"`,
  `--select "metrics/**/*.yml"`. Searches recursively via glob; keep `.yml`.
- **Tag** — `--select tag:critical`. Searches recursively for metrics whose
  `tags:` list contains that tag.

`--select "*"` selects everything. `--exclude / -e` (on `dtk run`) removes matches
(`--select "*" --exclude "metrics/staging/*"`). Metric names must be unique
across the project; duplicates raise an error listing the conflicting files.

## Exit codes

`dtk run`, `dtk autotune`, and `dtk clean` return a process exit code meant for
schedulers and CI to gate on:

| Code | Meaning |
|---|---|
| `0` | Success — every metric completed the requested steps. |
| `1` | Failure — any metric failed, the run aborted early, a startup/config/DB error occurred, or the selector matched no metrics. |
| `2` | Usage error — bad CLI arguments. |

A **skipped** metric never turns the exit code non-zero by itself — a skip is a
config choice, not a failure. Both switches skip: `enabled: false` on the metric
(skipped by `dtk run` *and* `dtk autotune` — no load, detect, alert or tuning) and
`autotune.enabled: false` (skipped by `dtk autotune` only). A run whose every
selected metric is disabled still exits `0`; only a selector matching **no metric
at all** is the exit-1 case. Other commands keep Click's default behavior (0 on
success, non-zero on any exception).

## `dtk run`

```bash
dtk run --select <sel> [--steps load,detect,alert] [--from DATE] [--to DATE] \
        [--full-refresh] [--force] [--profile NAME] [--report [PATH]] [--json]
```

- `--steps` — which of `load`, `detect`, `alert` to run (default all); they always
  execute in `load → detect → alert` order. Examples: `--steps load` (verify the
  query), `--steps detect` (rerun detection only), `--steps detect,alert` (skip load).
- `--from DATE` / `--to DATE` — `YYYY-MM-DD` or `YYYY-MM-DD HH:MM:SS`, UTC.
  Affects only the `load` step. `--from` overrides the metric's
  `loading_start_time`; `--to` defaults to now. An explicit `--to` bypasses a
  configured `loading_delay` (trusted verbatim); to fix a bucket already
  loaded before `loading_delay` was set, `dtk run --from <date before it>`
  reloads and overwrites it.
- `--full-refresh` — **destructive**: deletes the metric's datapoints and
  detections, then reloads from `loading_start_time`/`--from`. Use after
  changing the query or to recompute detections over history.
- `--force` — ignore a held lock and run anyway (also releases it on exit).
  Risky with concurrent runs; usually `dtk unlock` is the better recovery.
- `--profile` — override the project's default profile (e.g. run against staging).
- `--report [PATH]` — after the run, write a **self-contained HTML report** per
  metric (values + per-detector confidence bands + flagged anomalies + the alerts
  that fired + a summary, with client-side period selection). It is offline — open
  it in a browser, nothing leaves the page. The report reads the persisted `_dtk_*`
  tables, so even a `--steps load` run can produce one. Dual-mode: bare `--report`
  → `reports/<metric>.html`; `--report <dir>` → `<dir>/<metric>.html`;
  `--report file.html` → that file.
- `--json` — human-readable progress still goes to **stderr**; **stdout** gets
  exactly one JSON summary line for scripting/CI:
  `{schema_version: 1, command, project, selector, steps, started_at,
  finished_at, status: success|failed|error, metrics: [{name, status,
  steps_completed, datapoints_loaded, anomalies_detected, alerts_sent, error}],
  totals: {metrics, succeeded, failed, skipped, ...}, exit_code}`.
  With project `correlation.alert_grouping` on, also `alerts_folded` per metric,
  `totals.alerts_folded`, `alert_groups: [{kind, family, channel, lead, members,
  delivered, incident_id, incident}]` and `incidents: [{event, incident_id, family,
  channel, lead, members}]` (additive). Grouped alerts are delivered after the last metric
  (`ALERT GROUPS` log block).

## `dtk autotune --select <sel>`

Automatically chooses a metric's seasonality, detector type, hyperparameters and
history window, then writes an annotated `metrics/<name>__tuned_<id>.yml`. Reads
the metric's loaded datapoints (run `dtk run --steps load` first if empty), never
edits the original, never alerts. `--incidents FILE` enables supervised tuning
against labeled incidents; omit it and autotune **auto-discovers** the newest
labels in `incidents/<metric>/` (the store `dtk tune`'s **Save incidents** writes
— label there in Label/Review mode, then just run `dtk autotune`); with no labels
anywhere, an unsupervised objective is used. `--dry-run` searches without writing.
`--report [PATH]` writes the same
self-contained HTML report as `dtk run` for the tuned winner (default
`reports/<metric>__tuned_<id>.html`; `<dir>` or a `.html` file also accepted).
Full reference: {{guide:autotune}}.

## `dtk tune --select <sel>`

The **manual, interactive** sibling of `dtk autotune`. Opens a localhost browser
view of the metric's **real** persisted series and lets you turn the detector's
knobs (type — including **Manual bounds** with lower/upper sliders and
**Autoreg** with a **Lags** knob (windowed-only knobs hide for it) — threshold,
window, recency weighting + half-life, detrend, stabilization, smoothing, **seasonality groups**,
**direction** (both/up/down), alert `consecutive_anomalies` plus the
**anomaly_window** / **min_anomaly_share** fraction pair) while the confidence
band and flagged anomalies **recompute live**. The whole screen is a **chart-first
cockpit**: ONE chart (the windshield) fills the view, the live metrics ride
**pinned in a HUD over the chart** (the speedometer), and every control lives in an
**always-visible, mode-aware side rail** beside the chart (Tune shows the detector
knobs + effective config + Apply, Review the verdict actions, Label the capture
tools + incident list + Save, Autotune the search button + winning config), while
the controls that aren't detector-specific —
the **Points shown** data window, the alert rule (**direction** + **consecutive
anomalies** + the **anomaly_window**/**min_anomaly_share** pair) and the
**y = 0** toggle — stay visible in every mode. The chart is
**zoomable** (scroll/drag + navigator strip) with a **"Points shown"** trim slider.
The band is drawn wherever the detector scores (the same band the pipeline
persists), only lightly dimming the cold-start lead-in — so a long autoreg warm-up
(`2·window_size + lags`) no longer blanks the chart. The chart dims completely with
an explanation only when the detector scored **nothing** (window below
`min_samples`, Points shown too low, or a view full of gaps), naming the fixes
(raise Window size / Points shown, lower Lags / `min_samples`, disable stabilization).
Clicking **Apply** writes the chosen
config back into the metric YAML **in place** (autotune, by contrast, writes a new
`__tuned_<id>.yml` and never edits the original). Apply **merges** — it rewrites
only the detector(s) you tuned and keeps every **other** detector unchanged, so a
`manual_bounds` floor alongside a `mad` detector (and a `min_detectors: 2` alert)
survives a retune. If a metric configures **more than one detector**, a **Tuning
detector** picker in the Tune rail lets you choose which one to tune (the cockpit
shows one band at a time); switching re-seeds every knob from that detector, and
non-tunable detectors (`prophet`/`timesfm`) plus the ones you didn't
touch are listed as "preserved on Apply". Reads the metric's loaded
datapoints (run `dtk run --steps load` first if empty); the selector must resolve
to a single metric.

**Modes + alert review + live quality.** A **mode switch** picks which layers lead
and which interactions are armed on the one chart: **Tune** (band leads; incidents
recede to read-only context; hover a point for its window), **Review** (the fired
alerts lead, band ghosts — click an alert marker to cycle its verdict un-reviewed →
**valid** (green) → **false alarm** (slate); **Confirm all unreviewed valid** does
the lot), **Label** (band hides; **mark the real incidents** by drag, **Lasso
anomalies** — loop a cloud of anomaly dots, each consecutive run, gaps bridged up to
`consecutive_anomalies`, becomes one span — or **Threshold capture** every span past
a horizontal line, each widened to a full interval so the alert lands inside; the
painted window saves as `capture_windows`), and **Autotune** (**Run autotune**
launches the **real** `dtk autotune` engine **server-side** over the **window
currently shown** (the **Points shown** trim — the same series you see and score, not
the full history), using your marked incidents as ground truth, then **re-seeds every
knob** with the winner and shows the score + decision log; the band leads like Tune;
each run also streams a structured `LABELS → … → RESULT` log to the terminal, like
`dtk run`). The Autotune mode is **advisory** — it computes + re-seeds only and persists nothing (no
run record / `__tuned_<id>.yml` / detections, so `dtk tune` stays lock-free); review
the band and **Apply** to write it back. It honours the metric's `autotune:` block,
is supervised when incidents are marked (also sweeps the alert window —
`consecutive_anomalies` then the 2-D `anomaly_window` × `min_anomaly_share`
pair) else unsupervised, and needs the live server (unavailable under
`--no-serve`).
**Confirming an alert valid IS marking an
incident**: the confirmed streak becomes a first-class **ground-truth incident** that
shows in the Marked-incidents list (a read-only "✓ confirmed alert" row; its ✕
un-confirms the alert), counts toward recall + correct, and is written on Save — so a
clean metric whose alerts are all good is validated in a few clicks **without
hand-drawing spans**. The list, the live metrics and Save share **one** ground-truth
set (hand-marked spans **plus** confirmed-valid alerts, deduped by overlap).
**Deleting** an incident (the chart's ✕ / Delete key **or** the list's ✕) also
**retracts** any confirmed-valid alert verdict it overlapped, so it's fully removed
instead of reappearing as a "✓ confirmed alert" row — the chart-✕ and list-✕ behave
identically (a `false`-alarm verdict, and a confirmed alert that doesn't overlap the
deleted span, are left alone).
As you tune, a metrics bar shows **incident catch rate (recall)** — how many
ground-truth incidents (marked + confirmed) your config catches (an incident is
caught when an alert's anomaly **streak overlaps** it, not just the fire instant) —
**false-alert rate** (what share of alerts fall outside any incident and aren't
confirmed valid; "≈1 in N false", a decimal so a mostly-false rate doesn't round to
a misleading "1 in 1") — and **reviewed N/M**; only incidents within the loaded
window are scored. An optional **false-alert budget** (`false_alert_budget`, a
fraction in `(0, 1]`, on the **metric** then **project**, default `0.5`) gently flags
the false-alert chip when the rate exceeds it (tuning-only; labeling stays optional).
**Save incidents** writes a
versioned `incidents/<metric>/*.yml` — the same store `dtk autotune` reads, so the
same labels feed the next supervised tune (it seeds from the newest file on open,
**anchoring the budget-sized loaded window on the seeded incidents** — ending just
past the latest one rather than at the last datapoint — so they render/count
without an old outlier pulling the whole history in; per-alert verdicts persist as
an `alert_reviews:` metadata block and re-seed on reopen, re-bound to the moved
alerts by streak overlap). Saving incidents does not end the session; only **Apply**
does. A **y = 0 line** toggle (shared with `dtk run --report`) shows the metric
relative to zero.

Safe write-back: the config is validated before anything is written, the previous
YAML is archived under `metrics/.history/<metric>/`, and only then is the metric
overwritten (the merge keeps your other detectors verbatim; the re-emitted header
names what was updated vs preserved). The `.history/` archive is **not** discovered
as a live metric, so a tuned metric never collides with its own snapshots as a
"duplicate metric name". Takes **no pipeline lock** (it only edits a config file);
re-run `dtk run` afterward to recompute detections under the new config.
`--no-serve` writes a static read-only preview HTML instead (no write-back —
**Save incidents** downloads the labels file); `--from` / `--to` bound the window;
`--no-open` prints the URL without opening a browser.

## `dtk ui`

A **project-wide** localhost cockpit over every selected metric's alerting
behavior — the live counterpart to a one-off `--report` file. Opens an
**overview** table (grouped by `metrics/` subfolder, filterable by tag) with,
per metric a **label-free status**: `alerting` (an alert is open now), `noisy`
(> 3 alerts/week or > 15 % of the time in alert), `stale`, `ok`, `quiet`,
`no data` or `disabled`, with the reason on hover. Beside it come the share of
the window **in alert**, alerts in the window with the rate per week, the last
alert, data freshness, and a sparkline. The tiles lead with Alerting now /
Alerts a week / Noisy / Quiet / Stale, so it reads like a test suite for the
product's metrics.

Everything is **replayed** from stored detections through the same seam
`dtk run --report` uses, so the counts match what the pipeline would actually
have alerted. Alert ends are counted even with `notify_on_recovery` off. When
`incidents/<metric>/` labels exist (from `dtk tune`'s Label/Review + Save
incidents), recall / false-alert rate / reviewed show as a secondary line,
matched the same way the `dtk tune` cockpit's metrics bar does. Labels stay
optional. The same status fields come back from the MCP's
`get_metric_status` / `get_project_status` (plus a per-status summary).

```bash
dtk ui [-s/--select "*"] [--window 24h|7d|30d|90d|all|<duration>|<from>..<to>] [--profile NAME] [--no-open]
```

- `--select` — same selector syntax as `dtk run`; scopes which metrics the
  overview and pipeline panel cover (default `*`, everything).
- `--window` — the range the page opens with (default `30d`): a preset, any
  duration (`6h`, `2w`), or a UTC `<from>..<to|now>` range; change it in the
  browser afterward (the range rides in `?from=&to=`). MCP / `/api/v1` `window`
  arguments take the same forms.
- `--profile` — forwarded to the DB connection **and** to every subprocess
  the pipeline panel spawns.
- `--no-open` — print the URL instead of opening a browser tab.

Clicking a metric's name opens its page (`?metric=<name>`, also where an alert's
`web_url` lands) with five tabs: **Chart** (the same report `--report` writes,
drawn in the page; zooming it moves the time range), **Tune** (the `dtk tune`
cockpit in the page; Apply rewrites the YAML in place), **Settings** (the
editor below), **Incidents** and **History** (archived versions, labels,
autotune runs). The Overview's **Watched by** column describes each metric's
checks in words, and an incident opens its own page (`?incident=<id>`) with a
chart of how far each member fell. The Chart tab has a **Clean stale** card: it previews a `dtk clean --select
<metric>` dry-run (superseded detector generations + row counts, stale
alert-state ids), and — if anything is stale — an amber confirm strip offers
**Delete stale data**, which spawns the real `dtk clean --select <metric>
--execute` as a job (`clean` kind) sharing the run/autotune/unlock gate below;
on success the report reloads and the overview's stale chip clears. This is
the drift-mode `dtk clean --select` from inside the UI; `--orphaned-metrics`
(renamed/deleted metrics) stays CLI-only. A **pipeline panel** drives
the real CLI as subprocesses — `dtk run` (select/steps/from/to/force/
full-refresh), `dtk autotune`, `dtk unlock` — streaming their terminal
output live; **only one `run`/`autotune`/`unlock`/`clean` job runs at a
time** (they'd contend for the same pipeline lock anyway). **Tune** launches `dtk tune --select
<metric>` for a metric and opens its cockpit in a new tab — unlike
run/autotune/unlock/clean, **multiple tune jobs run concurrently**, since each is
its own isolated, lock-free session. The `dtk ui` server itself takes **no
pipeline lock** and never mutates anything — every spawned command behaves
exactly as if typed into a terminal.

### Managing metrics from the UI

The cockpit header has a **New metric** button, and every metric row an
**Edit** action (it opens the metric page's Settings tab); both open the editor with **two tabs sharing one
draft**: **Builder** — a structured form over the whole config (basics —
including both `profile` and the hybrid-mode `source_profile` as pickers —,
schedule/loading, seasonality, minimal detector rows with type + 1-2 key
params — fine-tuning belongs in `dtk tune` —, alerting with a channel
multi-select seeded from `profiles.yml` channel names, plus `suppress_until`
and (under Advanced) `timezone` / `links` / `cooldown_reset_on_recovery`,
`ai_context`, `lineage` (not declared / a measure + slice / a ratio); SQL in
a syntax-highlighted pane, `query_file` paths read-only; a **From OSI**
sub-tab compiles a pasted OSI semantic-model metric through the same code
path as `dtk osi import`) — and **YAML**, the raw text, kept for whole-config
pastes. The last-edited tab wins, never silently: leaving an edited YAML tab
validates server-side first and blocks the switch on error; leaving an
edited Builder re-emits the YAML. A debounced live-validation chip re-checks
the draft while typing — showing the Builder's friendly checks while the
YAML tab still mirrors the form, and a one-line `field — reason` summary of
server errors otherwise. Keys the form doesn't model (`autotune:`, `tables:`,
custom `template_*` bodies, unknown detector types/params, a multi-entry
alerting list)
round-trip verbatim, listed under "Preserved fields". Create writes
`metrics/[<folder>/]<name>.yml`; after a create, a **next-steps strip**
offers **Load & detect** (`dtk run --steps load,detect` for just that metric
— no alert step, so an untuned config can't spam a channel) and then **Open
tune** on the loaded series. **Save** validates
server-side **before any write**: YAML syntax → full `MetricConfig` → a deep
detector-params check (each factory-known detector is actually constructed) —
an invalid config lands in the editor's error pane with nothing written. A
successful save **archives the previous file verbatim** to
`metrics/.history/<metric>/` (the same archive `dtk tune`'s Apply writes,
excluded from metric discovery) and only then overwrites in place. A
YAML-tab save writes the text typed, comments intact (normalized only to end
with a newline); a Builder save **re-emits the YAML deterministically,
dropping hand-written comments** (the archive keeps the previous file; edit
comment-heavy files from the YAML tab). A save is refused when the file
changed on disk after the editor was opened (a `dtk tune` Apply or another
session saved first) — reopen the metric rather than overwrite it. A file
that doesn't parse opens YAML-only, with the parse error on the disabled
Builder tab. Renaming via `name:`
is allowed — uniqueness is enforced project-wide — and rows under the old name
stay in the `_dtk_*` tables until `dtk clean`. **Delete** lives in the edit
overlay behind an explicit confirmation step, and the server additionally
requires the request to echo the metric name back; it archives the file
(`…-deleted.yml`) before removing it, so a delete is reversible by hand, and
its `_dtk_*` rows likewise remain until `dtk clean`. While a `dtk tune` session
for that metric is running, Save and Delete are refused (its Apply would race
the edit). Like the rest of `dtk ui`, metric management takes no pipeline lock
and never touches the database — it only manages metric YAML files.

## `dtk test-alert <metric>`

Sends a mock alert (fake value/CI/severity) through the metric's configured
channels, using that alert config's own rule (`min_detectors` / `direction` /
`consecutive_anomalies`) and the project-name `[name]` prefix, so the preview
matches a real firing. Use it to verify webhook URLs, channel permissions, and
custom templates.

## `dtk unlock --select <sel>`

Every run records a `running` lock in `_dtk_tasks` and clears it on exit. If a
run is killed mid-flight (commonly the **DB restarting mid-run**), the lock is
left behind and later non-`--force` runs fail with
`Failed to acquire lock … Use --force`. `dtk unlock` clears it immediately
without running the pipeline. (Stuck locks also auto-expire after ~1 hour, so
the next normal run recovers on its own.)

## `dtk clean`

Editing metrics over time leaves stale rows in the internal tables. `dtk clean`
removes that drift. **Both modes dry-run by default** — pass `--execute` to
actually delete. Drift mode is also one click away, per metric, from `dtk
ui`'s metric page (**Clean stale**, on the Chart tab); `--orphaned-metrics`
stays CLI-only.

- **Drift mode** — `dtk clean --select <sel>`: for each still-existing metric,
  deletes `_dtk_detections` rows for `detector_id`s the config no longer
  produces (you changed a detector param / `seasonality_components`, or removed
  a detector), and `_dtk_alert_states` rows for alert blocks the config no
  longer produces. Datapoints are never touched (keyed only by timestamp).
- **GC mode** — `dtk clean --orphaned-metrics`: deletes all internal rows for
  metric names present in the DB but no longer defined by any YAML (renamed or
  deleted metrics). Ignores `--select`; asks for confirmation on `--execute`
  unless `-y/--yes`; refuses to run if the project defines no metrics or configs
  fail to parse (so a wrong directory can't wipe valid data).

## OSI interop (`dtk osi`)

`dtk osi` converts between [Open Semantic Interchange](https://github.com/open-semantic-interchange/OSI)
(OSI) semantic models and native detectkit metrics. It's a **separate, additive**
layer: it never runs the pipeline, takes no lock, and the converter package
(`detectkit/semantic/`) is not imported by load/detect/alert — so it can't affect
a running project. OSI is treated as an *interchange* format (define the KPI once,
consume in BI + AI), not an execution engine. OSI adoption is still early, so the
broadly-useful piece today is `ai_context` (see the metrics rule) — the converters
are a forward bridge for teams that already run a governed semantic layer.

- `dtk osi import <model.osi.yml> --metric <name> --interval <grain>` — the
  "enhanced init": resolve one OSI metric and **scaffold a normal native metric**
  (SQL `query`, interval, a starter detector, the metric's `ai_context`, and its
  `lineage` — the measure's total, or a slice with `--slice key=value`; a `--where`
  without `--slice` writes none). Review
  it, then commit like any hand-written metric. Targets:
  - `--target clickhouse` (default) — a direct `toStartOfInterval(...) GROUP BY`
    query from the dataset's physical `source` (ANSI→ClickHouse via **sqlglot**,
    the optional `[osi]` extra: `pip install 'detectkit[osi]'`).
  - `--target cube --cube <name> --time-field <dim>` — a Cube **SQL-API**
    `MEASURE(...)` query, so the metric runs through Cube and the alert matches a
    Cube dashboard's number by construction. Point its `profile` at a Postgres
    connection on Cube's SQL port.
- Only provably per-bucket-additive measures compile (`SUM`/`COUNT`/`COUNT(DISTINCT)`/
  `AVG`/`MIN`/`MAX` + ratios like `SUM(x)/NULLIF(COUNT(DISTINCT y),0)`). Window
  functions / non-aggregates / unknown aggregates are **refused** with a message
  to use `query_file:` — never a plausible-but-wrong series.
- `dtk osi compile <model> --metric <name> --interval <g>` prints just the SQL
  (for review). `dtk osi export [--select <sel>]` writes an OSI fragment carrying
  a lossless snapshot of the config in `custom_extensions[detectkit]` + the
  `ai_context` — a **one-way carrier** (`import` reads back only `lineage` from it;
  the metric YAML stays the source of truth).

```bash
dtk osi compile model.osi.yml -m total_sales -i 1h          # preview the SQL
dtk osi import model.osi.yml -m total_sales -i 1h -o metrics/  # scaffold a metric
dtk osi export -o semantic/detectkit.osi.yml                  # publish back to OSI
```

The `dtk ui` metric Builder's **From OSI** sub-tab does the import
interactively (paste a model, pick a metric/target, Compile) through the
same code path — see "Managing metrics from the UI" above.

## `dtk mcp`

A **read-only** [Model Context Protocol](https://modelcontextprotocol.io)
server for AI agents (any MCP client: Claude Code, Codex, Cursor, VS Code /
Copilot, Gemini CLI, …). Besides the project's data it serves these guides
(`list_guides`, `get_guide`, `search_guides`), the workflows as prompts, and
`validate_metric`; it starts without a project too, for setup. It is a
separate, additive command (needs `pip install 'detectkit[mcp]'`) that
contains **zero write paths**: no config edits, no label writes, no pipeline
runs, no schema creation. Thirteen tools: `list_metrics`, `get_metric`,
`get_metric_status`, `get_project_status`, `query_datapoints`,
`query_detections`, `replay_alerts` (reconstructs the alert timeline the same
way `dtk run --report` does — never reads `_dtk_alert_states`, never
dispatches), `get_autotune_history`, `get_incidents`, `get_related_metrics`
(a metric's family by declared `lineage` + metrics reading the same table + `learned` co-anomaly links from `dtk correlate` + `looks_derived`, undeclared pairs that look like a slice or move together),
`list_alert_groups` / `get_alert_group` (with alert grouping on: the alert groups delivered as one incident across runs — family, channel, lead, status, members; an event delivered as one carries `alert_groups` ids; not the `dtk tune` labels),
`list_anomaly_events` / `get_anomaly_event` (what broke, grouped into events
across metrics by `lineage` and shared source tables — metrics that only
overlapped in time are listed as `also_anomalous`, never merged; the project's
`correlation.scope_tags` limits same-source/neighbour reads to metrics sharing a
scope, and the `dtk ui` / `dtk serve` per-metric report shows a "Part of anomaly
events" section),
`get_server_info`.
Channel connection details/secrets in `profiles.yml` are never exposed —
`get_metric` lists alerting channels by name only.

```bash
dtk mcp --project-dir /abs/path/to/project [--select <sel>] [--profile NAME]
```

- `--project-dir` — resolved before `$DETECTKIT_PROJECT_DIR` before the
  current directory (an MCP client passes no cwd, so at least one must
  resolve; each mechanism searches upward for `detectkit_project.yml`).
- `--select` — scopes the whole session: every tool that names a metric
  refuses one outside this set (an access-control boundary, not just a
  default).

This is a **different thing** from a generic database MCP you may also have for
your own read access to the project's DB — `dtk mcp` answers in detectkit's
own terms (replayed alert decisions, detector identity, labeled incidents,
these guides), not raw SQL. Connecting it is one line in any MCP client, e.g.
`claude mcp add detectkit -- dtk mcp` or `codex mcp add detectkit -- dtk mcp`;
`dtk mcp --print-config` prints the JSON for clients configured by file.
`dtk mcp --help` has the full flag reference.

## `dtk serve`

The **hosted** sibling of `dtk mcp`, for a team instead of one assistant. One
server holds several projects and exposes the same read tools over Streamable
HTTP at `/mcp`, for a company MCP gateway in front. It adds `list_projects`, and
every other tool takes an optional `project` argument. It needs
`pip install 'detectkit[serve]'` and is also a container image
(`ghcr.io/alexeiveselov92/detectkit`). It is still read-only: no pipeline runs
and no config writes.

```bash
DTK_SERVE_MCP_TOKEN=... dtk serve --project /srv/monitoring --host 0.0.0.0 \
  --identity-header X-User-Email
```

- `/mcp` requires the bearer in `DTK_SERVE_MCP_TOKEN`. It comes from the
  environment only, never a flag.
- `--identity-header` names the header the gateway puts the person's identity
  in. It is logged with each call. Deploy where only the gateway can reach the
  service.
- The state database must be served (ClickHouse, PostgreSQL, MySQL/MariaDB,
  MotherDuck). A local DuckDB or SQLite file is refused unless `--allow-local-state` is
  passed (local trial only).
- `GET /health` takes no auth and touches no database; its `tables_ready` map says,
  per project, whether the state could be read at the last check. A project started
  before its state was readable checks again on use (at most every 10 s) and heals
  without a restart.
- With `--enable-writes`, each write tool is also a `POST` under `/api/v1`
  (`…/jobs/run`, `…/unlock/preview` → `…/unlock`, `…/metrics/{m}/proposals`, …) with
  a JSON body. The roles, confirmation tokens and audit are the same as over MCP.
  `GET …/audit` lists the audit log (operator).
- For people in a browser, put a sign-in proxy in front (Cloudflare Access, Google
  IAP, Pomerium) and pass `--identity-jwt-header` with `--identity-jwks-url` and
  `--identity-audience`: a request whose signed assertion verifies needs no bearer,
  and the person comes from it. A bad assertion is a 401.
- `/ui/{project}` serves the `dtk ui` overview. With `--enable-writes` it shows the
  viewer's role and offers what that role may do: run and stop your own job (editor),
  unlock, the alert step and the audit log in Activity (operator), clean (admin). With
  `--config-writes` an editor also gets the metric editor, whose Save opens a pull
  request in `pr` mode; delete is admin-only. **Tune** opens the metric page's Tune tab
  (an old `/tune/{project}/{metric}` link redirects there): Apply proposes the knobs (editor), Save incidents
  adds a labels file, Run autotune runs the advisory autotune as a job and re-seeds
  the knobs; without the role it is a preview. Without the flag it is read-only. On a big project, add
  `--overview-refresh 30`: the server keeps every row cached and rebuilds only the
  metrics that ran since. The page then opens with the whole table at once and
  receives only the rows that changed. It is off by default. `--overview-windows`
  (default `7d`) lists the ranges kept warm all the time; any other range is cached
  once opened, for `--overview-idle` seconds (default 3600), at most
  `--overview-max-windows` of them (default 8). `--read-cache-mb` (default 256) caps the
  memory per project the shared charts and incidents may hold; give the pod about that
  plus 300 MiB, whatever the number of metrics.
- The scheduler keeps running `dtk run`. `dtk serve` only reads what it writes,
  unless `--enable-writes` is on.
- `--enable-writes` adds tools that start real `dtk` jobs:
  - `run_pipeline` (default steps `load,detect`, so no alert);
  - `get_job` / `list_jobs`, and `stop_job` (the job's starter, or an operator);
  - `preview_unlock` → `unlock` and `preview_clean` → `clean`, two steps with a
    confirmation token.

  Each is checked against the caller's role, from the env email lists
  `DTK_SERVE_EDITORS` / `_OPERATORS` / `_ADMINS`. A call with no identity is
  read-only. Every call is audited in `_dtk_audit_log`, and jobs are kept in
  `_dtk_jobs`. Both tables are created only by this mode.
- `--config-writes pr` adds config proposals. The flow is `get_metric_source`
  (returns the YAML plus a `digest`), then `propose_metric_change` with that
  digest as `base_digest`. There is also `propose_metric_create`, and
  `preview_delete_metric` → `propose_metric_delete`.
  - Every change is validated first.
  - Each one becomes a pull request on `--git-repo`, opened by a bot account
    (`DTK_SERVE_GIT_TOKEN`) that names the person who asked. Nothing is live
    until it is merged.
  - `--config-writes local` writes in place instead.
  - The same mode also has `preview_suppress_alerts` → `suppress_alerts`
    (operator). They set `suppress_until` on the metric's alerting blocks. In
    `pr` mode the suppression starts only after the PR is merged and deployed.
  - It also has `save_incident_labels`, open to anyone identified. It adds a new
    versioned `incidents/<metric>/` labels file.
- `run_autotune` (editor, with `--enable-writes`) runs an **advisory** autotune of
  one metric as a background job. It takes no lock and persists nothing. Poll
  `get_job`: when `done`, `result` holds the winner, and with `--config-writes`
  on, `proposal` holds the merged YAML. `propose_autotune_result` with the
  `job_id` then opens the change, as a PR in `pr` mode.

## Common workflows

```bash
# First run of a metric
dtk run --select my_metric

# Cron loop (every interval)
dtk run --select "*"
dtk run --select "tag:critical"

# Backfill history
dtk run --select my_metric --from "2024-01-01"
dtk run --select my_metric --from "2024-01-01" --to "2024-02-01"

# Reprocess after config changes
dtk run --select my_metric --full-refresh                 # query changed → reload
dtk run --select my_metric --steps detect --full-refresh  # detector changed → recompute detections
dtk clean --select my_metric                              # then prune orphaned old detector/alert rows
dtk clean --select my_metric --execute

# Debug
dtk run --select my_metric --steps load     # does the query return data?
dtk run --select my_metric --steps detect    # does the detector fire?
dtk test-alert my_metric                      # do the channels work?

# Recover a stuck lock
dtk unlock --select my_metric
```

## Scheduling

detectkit has no built-in scheduler — drive `dtk run` from cron / systemd
timers / Windows Task Scheduler. Always `cd` into the project first:

```cron
*/10 * * * * cd /path/to/project && dtk run --select "*" >> /var/log/detectkit.log 2>&1
```

Pair scheduling with `error_alerting` (in `detectkit_project.yml`) so in-process
failures page someone; cron monitoring covers `dtk run` not running at all.

Beyond cron, orchestrators can gate directly on the process instead of parsing
logs: an Airflow `BashOperator`, a Dagster op, a Prefect task, or a CI job all
fail their step when `dtk run` / `dtk autotune` / `dtk clean` exits non-zero
(see "Exit codes" above), and can additionally parse `dtk run --json`'s stdout
summary for per-metric detail.

On GitHub Actions specifically, detectkit ships a ready-made composite action
instead of hand-rolling those steps: `uses: alexeiveselov92/detectkit@vX.Y.Z`
installs detectkit from PyPI and runs `dtk run` / `dtk autotune` / `dtk clean`
in a given project directory. It surfaces the 0/1/2 exit-code contract (see
"Exit codes" above) as the job's own outcome, and exposes the
`dtk run --json` summary as an action output for downstream steps to consume.

## Troubleshooting

- **"Metric not found"** — selector doesn't match. Use the bare name
  (`cpu_usage`, not `cpu_usage.yml`) for root metrics; check `ls metrics/`.
- **"Failed to acquire lock"** — a crashed run left a lock. `dtk unlock --select <m>`
  (or wait ~1h for auto-expiry).
- **"Connection refused"** — check `profiles.yml` and DB connectivity.
- **"No data loaded"** — run the query manually with sample dates; verify the
  `{{ dtk_start_time }}` / `{{ dtk_end_time }}` filter.
- **All points "insufficient_data"** — not enough history before `min_samples`;
  lower `min_samples`, or backfill more history with `--from`.

# Project UI

`dtk ui` opens an interactive, project-wide localhost page over the metrics
you already run: one overview of every metric's alerting behavior, a detail
view per metric, a panel that drives `dtk run` / `dtk autotune` /
`dtk unlock` and launches `dtk tune` — plus **New metric** / **Edit** actions
that create, edit, and delete metric YAML files, either through a structured
**Builder** form or the raw **YAML** directly — all from the browser instead
of memorized flags and a text editor. Like `dtk tune`, it is a
superstructure over the existing CLI and config files: the server itself
never runs the pipeline in-process, takes no pipeline lock, and never touches
the database; every pipeline action it takes is the same subprocess you'd
type in a terminal, streamed back into the page, and every metric-file edit
goes through the same validate-before-write, archive-before-overwrite
discipline `dtk tune`'s Apply uses.

## When to use it

- **A per-metric HTML report** (`dtk run --report`) is the fastest way to look
  at one metric after a run — a static, offline snapshot you can email or
  commit. `dtk ui` is the live, **whole-project** counterpart: instead of
  opening N report files, you get one page ranking every metric by how often
  it's alerting, which ones have gone stale, and which ones need attention —
  with the same report still a click away in an overlay.
- **`dtk tune`** is where you turn a detector's knobs against the metric's
  real series and watch the confidence band recompute live before writing the
  result back. `dtk ui` is the project-wide surface around it: it surveys
  every metric, drives the pipeline, and lets you create, edit, or delete a
  metric's YAML directly — but it doesn't recompute a detector live; when a
  metric needs that kind of work, its row's **Tune** button still opens the
  real `dtk tune` cockpit in a new tab.
- Reach for `dtk ui` when you're asking "what's alerting across the project
  right now", "which metrics have gone stale", or "did that config change
  actually reduce false alerts" — questions a single metric's report can't
  answer — and increasingly also for quick metric edits (a threshold tweak, a
  new tag, a config typo) you'd otherwise open a terminal and editor for.

## Starting it

```bash
dtk ui
```

This opens a local `127.0.0.1` server and your browser to the overview,
covering every metric in the project. Restrict or adjust it like any other
command:

```bash
# Only metrics tagged "critical"
dtk ui --select tag:critical

# Start with a shorter window than the 30-day default
dtk ui --window 7d

# Don't open a browser tab (e.g. over SSH — copy the printed URL instead)
dtk ui --no-open

# Point at a specific profile — also used by every dtk run/autotune/unlock
# the pipeline panel spawns
dtk ui --profile staging
```

`--select` accepts the same selector syntax as `dtk run` — a metric name, a
glob, or `tag:<name>` — and defaults to `*` (everything). `--window` only sets
the range the page opens with (`24h`, `7d`, `30d`, `90d`, `all`, any duration such as
`6h` or `2w`, or `2026-12-04..now`); change it freely once it's up (see
[The time range](#the-time-range)).

**A state file shared with `dtk run`.** `dtk ui` keeps its connection to the state
database open for as long as it runs. On a server database that is no problem. On a
local **DuckDB** file it is: only one process can hold the file read-write, so the
`dtk run` the pipeline panel spawns (or one from cron) conflicts with the open UI, and
you have to run-then-look. A local **[SQLite](databases-sqlite.md)** state file in WAL
mode has no such limit (one writer plus many readers across processes), so `dtk ui`
and `dtk run` on the same file just work.

## Reading the overview

Every metric gets one row, computed **fresh** for the selected window — the
numbers aren't cached snapshots, they're the same counts a real `dtk run`
would have alerted, because the anomaly / recovery / no-data counts are
**replayed** from the stored detections through the same pure
`AlertOrchestrator.replay` logic the HTML report uses (see
[Visualizing Results](visualizing-results.md#html-reports)). Rows load
**incrementally**: the table appears immediately and each metric's stats
stream in (a small `n/N` progress chip shows how many have landed), so a
large project never blocks on one slow metric — a failing one just marks its
own row. The stats consider only the metric's **current** detector
configuration: detections persisted by superseded configs (each retune or
autotune run changes a detector's identity) are excluded, so the counts answer
"how does the metric behave as configured today", not "what did some past
config once flag".

Most monitored metrics never get incident labels, so the **headline numbers
need none**. They read like a test suite: which monitors are failing right now,
which are noisy, which never speak.

- **Status** — one chip per metric, computed from the replayed alert timeline.
  Hover it for the reason. In precedence order:

  | Status | When |
  |---|---|
  | `alerting` | an anomaly alert is open at the end of the window (the failing test) |
  | `noisy` | more than 3 alerts a week, or in an alert more than 15 % of the time |
  | `stale` | the newest point is more than two intervals behind, beyond its own bucket and its `loading_delay` |
  | `ok` | it alerts now and then, and every alert closed |
  | `quiet` | no anomaly alert in the window |
  | `no data` | nothing loaded |
  | `disabled` | `enabled: false` in the config |

- **The tiles** sum these up: **Alerting now** (with names), **Alerts a week**
  across the project, **Noisy metrics** (with the worst one), **Quiet**, and
  **Stale metrics**.
- **In alert** — the share of the window the metric spent inside an anomaly
  alert, from its fire until it recovered, or until the window's end while still
  open. A metric can alert rarely and still sit in alert for days; this column
  catches that. Hover it for the longest quiet stretch. Alert ends come from the
  same replay, so they're counted even when `notify_on_recovery` is off.
- **Alerts in window** — how many anomaly, recovery, and no-data events fired,
  from the alert rule the metric actually has configured, with the **rate per
  week** beside it.
- **Last alert** — how long ago the most recent anomaly alert fired.
- **No-data events** — how many times the metric's latest expected point was
  missing or NULL (independent of the anomaly quorum).
- **Flagged points** — the share of scored points flagged by *any* configured
  detector (a union, so a two-detector metric isn't double-counted). It shows
  in the **In alert** tooltip.
- **Freshness** — how stale the last datapoint is relative to the metric's
  interval, shown as a status dot: green when the lag is under 2x the
  interval, amber under 6x, red at or beyond that (or no data at all); a lock
  icon marks a metric whose pipeline lock is currently held.
- **Sparkline** — a compact chart of the window's values with anomalous
  points marked, so you can eyeball the shape without opening the detail
  view.
- **Stale chip** — an amber `N stale` badge next to the metric's name when
  older, superseded detector generations are still stored (typically after a
  retune or an autotune run changed a detector's parameters). Hidden when
  there's nothing stale. It's a preview of what **Clean stale**, in that
  metric page, would remove (see below).

### Quality chips (only with labels)

If you've labeled a metric — `dtk tune`'s **Label** / **Review** mode, **Save
incidents** — its **Status** cell also shows **recall**, **false-alert rate
(FDR)**, and a **reviewed-alert count** as a second line under the chip (hover
it for the valid/false breakdown). The project-level **Labeled recall** and
**False-alert rate** tiles appear only when some metric is labeled.
These are computed the same way the `dtk tune` cockpit's
metrics bar computes them: matched on **streak-span overlap** (an incident
counts as caught when an alert's whole anomaly streak overlaps it, not just
the instant it fired), against the union of hand-marked incidents and
confirmed-valid alerts. A metric with no `incidents/<metric>/` file simply
shows no chip — labeling stays entirely optional.

### Evaluating a project with no labels at all

You don't need to label anything to get value out of `dtk ui`. Sort by
**Status** (most actionable first: alerting, noisy, stale) or by **In alert**,
open each one's page
to eyeball its chart and confidence band on its Chart tab, and use your
own judgment on whether what's flagged looks real. Labeling only adds a
second, quantified read (recall/FDR) on top of that — it's the same
eyeball-first workflow `dtk tune` supports with no incidents marked.

## The four places

The header has four places, each answering one question. Each opens with a heading
and one sentence that says what it is for.

| Place | Answers |
|---|---|
| **Overview** | Is anything broken right now, and how did each metric behave? |
| **Incidents** | What broke, which metrics broke together, and what was sent about it? |
| **Relations** | Which metrics belong together, and why does that matter? |
| **Activity** | What ran from here, and who changed what? |

The place is kept in the address (`?view=incidents`, `?view=relations`,
`?view=activity`), so a reload or a shared link opens the same one. Links made before
v0.96.0 still work: `?view=events` and `?view=groups` open Incidents,
`?view=families` opens Relations and `?view=audit` opens Activity.

## The time range

Overview and Incidents read one shared range; the control sits beside the place's
heading (Relations and Activity don't read it, so it hides there).

- **The button says the range in words**: `Last 7 days`, `Today`, `Yesterday`, or the
  dates of a range you picked, `8 Dec 14:00 → 18:00`. Hover it for the exact span. Every
  time is UTC, like every stamp on the page.
- **‹ ›** move the range back or forward by its own length; moving forward until it
  reaches now makes it live again. **Zoom out** doubles it.
- **Live** shows when the range ends now. The page then refreshes every minute while
  the tab is visible (Incidents waits while you have an incident open). **Go live**
  jumps to the same length ending now.
- **The popover** has quick ranges (1h, 6h, 24h, 3d, 7d, 30d, 90d, Today, Yesterday,
  All), a context row on Incidents (*Around the incident you opened*: the incident,
  padded by its own length), one text field (`12h`, `3d`, `2w`, `yesterday`,
  `8 Dec 14:00 – 18:00`, `8 Dec – 10 Dec`), From / To fields (`now − 7d` or a date;
  `now` or a date), and your three most recent ranges.
- **The range is in the address** as `?from=&to=` (`from=now-7d`, or
  `from=2026-12-08T14:00&to=2026-12-08T18:00`), so a reload or a shared link opens the
  same range. An old `?window=7d` link still works.
- **A range in the past is respected at both ends.** The overview's rows, the
  incidents and the detail report stop at its end, and an incident that ran past it
  reads as *Over* at the range's end, never *Still going*.

## Incidents: what broke together

**Incidents** lists the window's anomaly events across metrics as one table grouped by
day, newest first. An *incident* is the page's word for an anomaly event: the MCP tool
[`list_anomaly_events`](mcp.md#tools) and the API keep the name *event*.

**What groups metrics into one incident.** An incident groups the anomaly (and no-data)
streaks of metrics that overlap in time **and** are related by structure:
- a declared [`lineage`](configuration-metrics.md#lineage-object-optional) family: a
  total and its slices, or a ratio and its parts;
- or a source table their SQL shares;
- or, with [`correlation.learned_links`](configuration.md#correlation-object-optional)
  on, a link [`dtk correlate`](../reference/cli.md#dtk-correlate) learned.

Metrics that were merely anomalous at the same moment are not merged: being anomalous
together is not proof of one cause, and on a growing project merging on time alone
welds unrelated things together.

**Each row** has five columns:
- **Status**: *Still going*, *Over*, or *No alert* for a blip;
- **What broke**: the headline metric (the family's total when the total is in it), how
  many related metrics broke with it, and each member with its deviation from its own
  expected value (`orders__eu −37%`);
- **Started** and **Lasted** (to the newest point, "so far" while it is still going);
- **Sent**: what reached a channel. With
  [alert grouping](alerting.md#incidents-across-runs) on, a family that alerted together
  reads "one message to *channel* for N metrics" (the MCP tool
  [`get_alert_group`](mcp.md#tools) shows the group). Otherwise it reads "one alert" or
  "N alerts, one per metric".

By default only incidents where some metric alerted are listed. A checkbox shows how
many blips the alert rules judged too small, and adds them (`?blips=1` keeps it on).

**Click a row** to open it in place, in three numbered sections:
1. **How far each metric moved**: each member's move off its expected value, its role
   (the total, a slice, reads the same table, …), its span, whether it alerted, and for
   a slice its share of the total's move, which tells which slice the incident lives in.
2. **What happened, in order**: one line per step, with a second line that says why.
   A member broke; another joined (and the relation that joined it); the alert went out
   (and whether grouping made it one message); it is still out of range and no new
   message is sent.
3. **Unusual at the same time, but not part of it**: the metrics anomalous in the same
   window with no connection to these, each with a link to its own incident.

Click any metric name to open its page.

**Scopes.** On a large project, set
[`correlation.scope_tags`](configuration.md#correlation-object-optional) so same-source
edges and "also anomalous" neighbours are only sought between metrics sharing a scope
(for example one product); declared lineage still crosses scopes.

**On a metric's page.** The Chart tab has a section **Part of anomaly events with
other metrics (N)** above the alerts list: one row per event in the page's window that
the metric took part in, where some member alerted and at least one other metric was
involved (as a member or an "also anomalous" neighbour). Each row shows the span (and
"ongoing"), the metric's role (`leads the event`, or e.g. `slice of orders · 40% of its
deviation`), its deviation off the band center, the other members with their role and
whether they alerted, and the unrelated also-anomalous metrics. Click a row to zoom the
chart to the event. A metric with no shared event shows no section. The same section
appears in `dtk serve`'s report and web view; `dtk run --report` has no project-wide
view, so its report is unchanged.

## Relations: which metrics belong together

**Relations** shows every way detectkit relates two metrics, one tab per kind of
connection, each with its count:

- **Families**: the declared [`lineage`](configuration-metrics.md#lineage-object-optional).
  The families are listed on the left, each with its number of slices, how many members
  are alerting, and how many undeclared slices were found for it. The selected family is
  on the right as a tree: the total, its slices with their filter from coarse to fine,
  and the ratios built on it, each with its live status.
- **Same table**: tables that two or more metrics read, found in their SQL. A table
  whose readers are all one family is not repeated. A table most metrics read (a
  calendar, a users dimension) relates nobody and is named on one quiet line.
- **Broke together**: the links [`dtk correlate`](../reference/cli.md#dtk-correlate)
  learned from history, one sentence each: "When A breaks → B breaks too, in 6 of 8
  incidents, 4.0× chance".
- **Not connected**: metrics nothing joins to any other, with how to connect one.

Under the tabs, one line says where the selected kind comes from and what it does in
**this** project, as Yes/No chips read from the config:

| Kind | One incident | One alert message | Shown as related |
|---|---|---|---|
| Families | Yes | Yes with `correlation.alert_grouping` | Yes |
| Same table | Yes | No | Yes |
| Broke together | Yes with `correlation.learned_links` | No | Yes |

**Look for undeclared slices** on the tab bar runs the 30-day "looks derived" check
(the same check as `dtk lineage check`; it reads every metric's data, so it runs only on
request). A finding appears as a dashed row inside the family it would join, with why
it looks like a slice. Confirm it by declaring `lineage` on the metric, or list the pair
in `correlation.independent`. A pair outside any family appears under **Not connected**.

Every metric carries a dot with its current status and opens its detail.
`?view=relations&tab=tables` opens the page on one tab.

**On a metric's page**, the **Related metrics** card lists the same
links for that one metric: its family (its total, wider or narrower slices, sibling
slices, ratios), the metrics on its tables, the learned links, and the pairs that
look derived. Click a metric to open it. A metric with no relations shows no strip.

## Activity: what ran, and who changed what

**Activity** shows, top to bottom:
- **Running now**: the jobs in progress, with **Follow log**, **Stop** and, for a
  tune job, **Open tuner**;
- **What ran**: the finished jobs, newest first, with the result (and exit code on a
  failure) and how long each took. `dtk ui` keeps them in memory, so the list covers
  this session's jobs only. Runs from a scheduler or a terminal are not listed;
- **Who changed what** (on [`dtk serve`](hosted-platform.md) with writes, for operators
  and up): the audit log of every write action, refused and failed ones included.

The header's jobs chip still opens the quick jobs drawer.

## Light and dark

The UI, the Tune cockpit and every HTML report share one theme. The button at
the right of the header cycles **Auto → Light → Dark**. **Auto** (the default)
follows your system setting and changes with it. Your choice is remembered in the
browser and applies to all three pages; the metric page's chart follows
the page it opens from. Logs and the YAML/SQL editors stay dark in both themes,
like code blocks.

## Tags and folder grouping

The metrics table groups rows by their `metrics/` subfolder (root metrics
under `metrics/` itself), with a per-folder alert total in the group header —
useful once metrics are organized by team or domain. A tag strip above the
table lets you filter to one tag at a time (or reset to **All**); untagged
metrics group under `untagged`.

## The metric page

Click a metric's name to open its page. The address is `?metric=<name>` (plus
`&tab=…`), so a reload or a shared link opens the same page, and an alert's
`web_url` lands here. The page has five tabs:

| Tab | What it holds |
|---|---|
| **Chart** | Now / Alerts / Time in alert / Watched by tiles, then the metric's report — values, each detector's band, the anomalies and the alerts — drawn in the page. Zooming or panning the chart moves the time range control; three times the range is loaded, so zooming out is instant. Below it: *How it is watched*, *Related metrics* and **Clean stale**. |
| **Tune** | The `dtk tune` cockpit, in the page. Apply rewrites the metric's YAML (the previous file is archived under `metrics/.history/`), and the page re-reads it. Save incidents and Run autotune work as in the [Tuning guide](tuning.md). |
| **Settings** | The describer's sentences, then the Builder + YAML editor (see [Managing metrics](#managing-metrics)). Viewers who can't edit see the YAML read-only. |
| **Incidents** | The Incidents table, filtered to this metric. |
| **History** | Archived versions of the YAML, saved incident labels, autotune runs and the last run; **View** opens any archived file. |

The time range shows on Chart and Incidents; the other tabs don't read it.

### Watched by

The Overview's **Watched by** column says how each metric is checked in a few words
(`mad + bounds · by hour of day`, `every 10min`). The chevron at the start of a row opens
the same thing as sentences, one per part of the config, each with the knobs it came from:

- *Expected value* — e.g. "The median of the same hour of day over the last 30 days,
  ± 3 typical deviations."
- *Hard limits* — `manual_bounds`, e.g. "Never below 0."
- *Alerts when* — the first enabled alerting block, e.g. "Any detector flags it, for 2
  points in a row."
- *Data and delivery* — the interval, the loading delay, the channels and the cooldown.

## The incident page

A row in Incidents opens the incident's own page (`?incident=<id>`):

1. **How far each metric fell** (or *moved*) — one line per member, as the gap from
   that metric's own expected value (the middle of its band), so metrics on different
   scales share one axis. The incident is shaded and the alerts that went out are marked.
   Below it, why these metrics are in one incident.
2. **What happened, in order** — each step with the reason it happened.
3. **Unusual at the same time, but not part of it** — metrics that broke in the same
   window with nothing joining them to this incident. When the incident has a family and
   the neighbour declares no lineage, **Add to the … family** opens that metric's Settings
   with `lineage: measure: …` already filled in; review it and save (on `dtk serve`, a
   save opens a pull request when config changes go through one).

## On a phone

Under 720 px the four places move to a bottom dock, the table rows become cards, the tag
filters scroll in one row, and every target is at least 44 px. The page respects the
notch and the home bar (safe areas). It is installable: the page links a web manifest
and icons, and sets `theme-color` for light and dark. On `dtk ui` the manifest and the
start URL carry the session token; the icons need none.

## Running the pipeline from the UI

The pipeline panel is a convenience layer over the CLI, not a different code
path: clicking **Run** spawns the **same** `dtk run` you'd type in a
terminal — with the same selector, `--steps`, `--from`/`--to`, `--force`, and
`--full-refresh` options — as a subprocess, and streams its output into a log
terminal live. **Autotune** and **Unlock** work the same way for
`dtk autotune` and `dtk unlock`.

Because a spawned `dtk run` takes the **same pipeline lock** as any other run,
`dtk ui`'s panel doesn't create a second way for two runs to race the same
metric: only **one** `run` / `autotune` / `unlock` job is allowed at a time
from the panel, and starting a second one while the first is still going is
refused. This mirrors the lock's own behavior — you'd hit the same
"failed to acquire lock" running two terminals side by side.

`dtk ui` itself never runs the pipeline in-process and takes no lock of its
own; it only spawns and streams these commands.

## Launching Tune

A row's **Tune** opens the metric page on its **Tune** tab: the cockpit runs in the
page, on the series `dtk ui` already reads, with no extra process. Apply writes the
metric's YAML in place, exactly like `dtk tune`'s Apply. Running `dtk tune` from a
terminal still works and is unchanged.

## Cleaning stale detector data

Retuning a metric (by hand in `dtk tune`, via `dtk autotune`, or by editing a
detector's parameters here) changes that detector's identity, so its old
detections keep accumulating in the internal tables under the superseded
`detector_id` — the same drift `dtk clean --select <metric>` is for. The
overview's **stale chip** flags it; to act on it, open the metric and use the
**Clean stale** card on the metric page's Chart tab:

1. It fetches a read-only preview — the same dry-run `dtk clean --select
   <metric>` prints — listing the superseded detector generations (with row
   counts) and any stale alert-state ids. Nothing stale → a toast says so and
   stops there.
2. Otherwise an amber confirmation strip appears above the report: "Permanently
   delete N superseded detector generation(s) — X detection row(s) … ?" with
   **Cancel** / **Delete stale data**. If the metric's config currently defines
   no detectors or alerting at all, the strip carries the same loud warning the
   CLI prints in that case (usually a sign the config is mid-edit).
3. Confirming spawns the **real** `dtk clean --select <metric> --execute` as a
   subprocess job — visible in the jobs drawer like `run`/`autotune`/`unlock`,
   sharing their one-pipeline-job-at-a-time gate. No new mutation path is
   added; it's the same command you'd type in a terminal.
4. On success, the report reloads (only the current config's detectors remain)
   and the metric's overview row refreshes, clearing the stale chip.

This covers **drift** for one metric at a time, without leaving the page. The
other `dtk clean` mode — `--orphaned-metrics`, garbage-collecting metrics
that were renamed or deleted — stays CLI-only: deleting or renaming a metric
in this UI still leaves its old rows waiting for `dtk clean --orphaned-metrics`
(see [Creating, editing, deleting](#creating-editing-deleting) below).

## Managing metrics

Every row's **Edit** action, and a **New metric** button in the header, open a
full-screen editor with **two tabs sharing one draft**: **Builder** — a
structured form over every metric parameter — and **YAML** — the raw text,
kept for experts who paste whole configs. The last-edited tab wins, and never
silently: switching away from an edited YAML tab first validates it
server-side and blocks the switch on error, so the two views can't hold
diverging state; switching away from an edited Builder re-emits the YAML, so
you can always inspect exactly what will be written. A live validation chip
in the footer re-checks the draft as you type (debounced; the same
server-side validation Save runs), so most errors surface before you ever
click Save. While the YAML tab still holds the Builder's own re-emit
(nothing hand-typed since the two views last agreed), the chip shows the
Builder's friendly checks — the same "name is required" in both tabs;
hand-edited YAML gets the server verdict, summarized to one readable
`field — reason` line (the full error text stays in the chip's tooltip).

### The Builder

The Builder covers the whole config as form controls: the basics (name,
description, tags, profile, `source_profile`, enabled), schedule & loading
(interval with common presets, `loading_start_time`; `loading_delay`,
`loading_batch_size` and `query_columns` under an advanced fold),
seasonality-feature checkboxes, detector rows, alerting, `ai_context`, and
[`lineage`](configuration-metrics.md#lineage-object-optional): not declared, a measure
(with an optional slice of `dimension: value` rows; none = the total), or a ratio of two
measures. A lineage block of another shape stays a preserved field.

- **SQL gets a real code pane** — syntax-highlighted (keywords, strings,
  comments, numbers, and the Jinja `{{ dtk_start_time }}`-style variables),
  not a plain textarea. A metric that uses `query_file:` shows the path
  read-only instead: edit the file on disk (or switch to the YAML tab); the
  Builder never converts a `query_file` into an inline query.
- **Detector rows are deliberately minimal** — the type plus one or two key
  parameters (threshold and window size; lags for `autoreg`; lower/upper
  bounds for `manual_bounds`). That's intentional: picking a detector and a
  rough starting point belongs here, but fine-tuning belongs in the
  [`dtk tune` cockpit](tuning.md), against the metric's real series — the
  form says as much next to the rows.
- **Both profiles are pickers.** `profile` chooses where the metric's
  `_dtk_*` state lives; `source_profile` (right below it) is
  [hybrid mode](hybrid-mode.md) — run this metric's load SQL against a
  different profile's database while state stays put. Source-only backends
  (Snowflake, BigQuery, Trino) are valid *only* there, so a hybrid metric can be
  created start to finish in the browser.
- **Alerting is form-first too**: channels come as a multi-select seeded from
  the channel names in your `profiles.yml` (names and types only — channel
  configs and secrets never reach the browser), alongside direction,
  consecutive anomalies, no-data / recovery toggles, the cooldown and
  **Suppress until** (the operational mute — see
  [Cooldown, suppression & recovery](alerting-cooldown-recovery.md));
  `min_detectors`, the `anomaly_window` + `min_anomaly_share` pair, mentions,
  `dashboard_url`, extra `links`, the display `timezone` and
  `cooldown_reset_on_recovery` sit under an advanced fold.
- **Nothing you don't edit is lost.** Config keys the form doesn't model — an
  `autotune:` block, `tables:`, a custom alert `template_*` message body, a
  detector parameter the row doesn't render (say `smoothing`), a detector type
  the picker doesn't know (`prophet`, `timesfm`), a multi-entry alerting list —
  round-trip verbatim and are listed in a **Preserved fields** section so you
  can see what's riding along.
- **One caveat: comments.** Saving from the Builder re-emits the YAML
  deterministically, and hand-written comments don't survive a re-emit — the
  editor warns about this when the file has any, and the previous file is
  always archived first (see below), so nothing is unrecoverable. When a
  file's comments matter, edit it from the YAML tab, which still writes your
  text verbatim.

### From OSI

The query source has a second sub-tab, **From OSI**, for teams with a
governed [OSI semantic model](osi.md): paste the model, the page inspects it
server-side and lists its metrics, pick one and a target — `clickhouse` or
`cube` — and **Compile**. This is the exact code path `dtk osi import` runs,
so the Builder and the CLI produce identical output: the compiled SQL lands
in the code pane, the metric's description, `ai_context` and `lineage` seed the form,
and the sql-fingerprint is recorded as a header comment in the emitted YAML.
The `clickhouse` target needs the optional `[osi]` extra (sqlglot) — the
error message says so if it's missing; the `cube` target doesn't.

### Creating, editing, deleting

- **New metric** opens the Builder seeded with sensible defaults (the YAML
  tab holds the equivalent starter template) and an optional folder field, so
  a new file can land in a `metrics/` subfolder instead of the root. **Create
  metric** validates server-side and writes `metrics/[<folder>/]<name>.yml`,
  with the filename derived from the metric's `name:`. The new metric joins
  the current session immediately — even if it wouldn't match the `--select`
  the server was started with — so you don't need to restart `dtk ui` to see
  it in the overview.
- **After a create, a next-steps strip closes the loop**: **Load & detect**
  spawns `dtk run --steps load,detect` for just that metric — deliberately
  *without* the alert step, so an untuned starter config can't spam a real
  channel — and once the job succeeds, **Open tune** unlocks and opens the
  `dtk tune` cockpit on the freshly loaded series. That's the intended flow:
  create with rough defaults, load real data, then tune the detector against
  it.
- **Edit** opens the metric on the Builder whenever the file parses; a file
  that doesn't (hand-edited on disk into a broken state) opens YAML-only,
  with the parse error shown on the disabled Builder tab — fix it in YAML and
  reopen. Saving from the YAML tab behaves exactly as before: the text you
  typed lands on disk, comments and formatting intact (normalized only to
  end with a newline). Either way, Save first **archives the previous file
  verbatim** to `metrics/.history/<metric>/<metric>-<stamp>.yml` — the same
  archive `dtk tune`'s Apply writes to, and excluded from metric discovery,
  so it never collides with the live file as a duplicate name.
  Saves are also **conflict-checked**: if the file changed on disk after the
  editor was opened — a `dtk tune` Apply landed, another tab saved, or you
  edited the file directly — Save is refused with a clear message instead of
  silently overwriting the newer version; reopen the metric to pick up the
  latest text.
  Renaming a metric (changing its `name:`) is allowed; uniqueness is checked
  against the whole project. A rename leaves the old name's rows in the
  `_dtk_*` tables behind — run [`dtk clean`](../reference/cli.md#dtk-clean)
  to prune them once you're sure the rename stuck.
- **Delete metric** lives inside the edit overlay, behind an explicit
  confirmation step — you can't delete from the row itself. The server
  additionally requires the confirmation to echo the metric's name back, so a
  stray click can't remove a file. Deleting archives the file to
  `metrics/.history/<metric>/<metric>-<stamp>-deleted.yml` and then removes
  it from `metrics/`; its rows stay in the `_dtk_*` tables until `dtk clean`
  prunes them, and since the archived copy is a verbatim snapshot, the delete
  is reversible by hand — restore the archived file and it's a live metric
  again.
- **Validation happens before anything is written**: YAML syntax first, then
  full config validation, then a deep check of each detector's parameters (by
  actually constructing it) — the same discipline `dtk tune`'s Apply uses. An
  invalid config never touches the filesystem; it comes back as an error in
  the editor's error pane so you can fix it in place. The live chip runs the
  same validation while you type, but it's advisory — Save's own response is
  authoritative.
- **If you're tuning the metric at the same time**, Save and Delete are
  refused while a `dtk tune` session for that metric (launched from this UI)
  is still running — the tuner's own **Apply** would otherwise race your
  edit. Close or apply the tune session first.

None of this touches the database: create/edit/delete only read and write
metric YAML files under `metrics/`, the same files you'd otherwise edit by
hand.

## Security note

`dtk ui` binds to `127.0.0.1` only — it is not reachable over the network.
Every route, including the page itself, requires a random token minted when
the server starts (the URL the CLI prints already carries it) — this also
guards the metric create/edit/delete routes, which only ever write inside the
project's `metrics/` directory. There is no authentication beyond that token,
so treat the printed URL like you would a local `dtk tune` session — don't
share it, and stop the server (Ctrl-C) when you're done. A fresh token is
minted each time you start `dtk ui`.

## Advanced

- **The `all` window is capped.** To keep a page with years of 1-minute data
  from melting the browser or the database, the overview's `all` preset loads
  at most ~20,000 points per metric (bounded from the most recent datapoint
  backward). Metrics with less history than that are unaffected.
- **The metric page's `all` differs from the overview's.** The Chart tab draws
  the same report `dtk run --report` produces, so its own `all`
  period follows the report's convention — the most recent 1,500 points —
  which is a tighter cap than the overview's ~20,000-point limit used for the
  table's stats and sparkline.

## See also

- [Visualizing Results](visualizing-results.md) — the per-metric HTML report
  and BI recipes `dtk ui`'s metric page and replay logic build on.
- [Tuning a Detector by Hand](tuning.md) — the cockpit `dtk ui`'s **Tune**
  button opens.
- [Auto-tuning a Detector](autotuning.md) — the engine behind the pipeline
  panel's **Autotune** button.
- [CLI reference](../reference/cli.md#dtk-ui) — `dtk ui` flags.

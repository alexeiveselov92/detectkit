---
paths:
  - "detectkit/reporting/**"
  - "detectkit/ui/**"
  - "detectkit/control/overview.py"
  - "detectkit/control/health.py"
  - "detectkit/control/metric_files.py"
  - "detectkit/control/jobs.py"
  - "detectkit/cli/commands/ui.py"
  - "website/src/scripts/ui/**"
  - "website/src/scripts/report/report.ts"
  - "website/src/scripts/core/**"
  - "website/scripts/gen-report-bundle.mjs"
  - "website/scripts/gen-ui-bundle.mjs"
  - "tests/unit/test_ui*"
  - "docs/guides/project-ui.md"
  - "docs/guides/visualizing-results.md"
---

# Architecture — reports and the project UI

> Part of the contributor context, split out of the always-loaded core [architecture.md](../architecture.md). Claude Code loads this file when a session touches a matching path (`paths:` above). Facts about this area land **here**, never in the core. Keep it under 40 000 characters (`wc -m`).

## Reporting (`dtk run --report`)

`detectkit/reporting/` turns the persisted internal tables into one
**self-contained HTML report** per metric — the same self-contained offline
delivery model (inline JS, baked payload, nothing leaves the browser). It lets a
user *see how a metric actually performed* — values +
per-detector confidence bands + flagged anomalies + the alerts that fired + a
summary, with client-side period selection (24h / 7d / 30d / All + zoom/pan) and
an alerts list — without standing up BI / SQL / a 3rd-party charting tool.
`dtk run --report [PATH]` (after a run) and `dtk autotune --report [PATH]` (for
the tuned winner) both emit one; because the builder reads the stored `_dtk_*`
rows, even a `--steps load` run can produce one. `--report` is dual-mode: bare
`--report` → default path (`reports/<metric>.html`; autotune:
`reports/<metric>__tuned_<id>.html`), `--report <dir>` → `<dir>/<metric>.html`,
`--report file.html` → that file (`_resolve_report_path` in
`cli/commands/run.py`).

The pipeline is two pure functions:

- `builder.build_report_payload(...)` reads `_dtk_datapoints` +
  `_dtk_detections` (via `load_datapoints` / `load_detections`) and **replays
  alerts** into a JSON payload. The detector band series is derived straight from
  the stored detection rows, so the report shows *what actually ran*.
- `html_report.render_report_html(payload)` inlines the pre-built renderer bundle
  `detectkit/reporting/assets/report.js` + the baked payload into one HTML file.

**Alert replay seam.** Alerts are not read from `_dtk_alert_states` (that is
last-writer-wins *state*, not an event log). Instead the builder calls the pure
`AlertOrchestrator.replay(...)` (`alerting/orchestrator/_replay.py`,
returning `ReplayedEvent`s) to reconstruct the anomaly / recovery / no-data
timeline over the period by re-walking the **real** decision logic, with no
dispatch, no state writes and no wall-clock (see the Alerting section).

**Shared rendering core.** `assets/report.js` is a committed generated asset (the
`bot-icon.png` generated-asset pattern) built by
`website/scripts/gen-report-bundle.mjs` from the **same** framework-free
TypeScript core (`website/src/scripts/core/canvas.ts`) shared with the `dtk tune`
cockpit and the website's interactive playground, so all three draw from one
low-level rendering core. The bundle ships in the wheel
(`[tool.setuptools.package-data]` `"detectkit.reporting" = ["assets/*.js"]` +
MANIFEST.in) and must be regenerated when the renderer TS changes.

## Project UI (`dtk ui`)

`detectkit/ui/` is a **project-wide** cockpit over the same persisted `_dtk_*`
tables: one **overview** of every selected metric's alerting behavior (grouped
by `metrics/` subfolder, filterable by tag), a per-metric **detail** view (the
existing HTML report in an overlay, with a **Clean stale** action pruning
superseded detector generations), and a **pipeline panel** that drives
`dtk run` / `dtk autotune` / `dtk unlock` / `dtk clean` as subprocesses (plus
`dtk tune`, launched per metric in a new tab), plus **metric management** — creating,
editing and deleting metric YAML files from the browser, through a structured
**Builder** form or the raw **YAML** tab. Invoked by `dtk ui
[-s/--select "*"] [--window 30d] [--profile] [--no-open]`
(`cli/commands/ui.py`), which mirrors
`run_command`'s build order (find_project_root → `ProjectConfig.from_yaml_file`
→ `select_metrics` → `ProfilesConfig`/`create_manager` → `InternalTablesManager`
→ `ensure_tables()`) before handing off to `serve_ui(...)`. The package is a
*door* over the control layer (see "The control layer" below): `server.py`
(`build_ui_server`/`serve_ui` — routes + token auth, each handler a call into
`control.queries` / `control.actions`), `html.py` (`render_ui_html`), and the
committed `assets/ui.js`. The overview builder (`control/overview.py`), the job
registry (`control/jobs.py`) and the metric-file seam (`control/metric_files.py`)
that the sections below describe live in `detectkit/control/`, shared with
`dtk mcp`. The bundle is built by
`website/scripts/gen-ui-bundle.mjs`.

**A superstructure, not a new execution path.** `server.py` is a
`ThreadingHTTPServer` mirroring `tuning/server.py`'s patterns (per-request
try/except → 400 and keep serving; a `Content-Length` guard on POSTs), with two
deliberate differences from `dtk tune`'s server: **every** route — GET and
POST — checks the `?token=` query param (tune only guards POSTs), and it
**never self-shuts-down** (`serve_forever(poll_interval=0.3)` until Ctrl-C;
`finally:` runs `jobs.shutdown()` + `server_close()`). A single
`threading.Lock` (`db_lock`) serializes every DB-touching route — the manager
holds one connection, the same reason `dtk tune` serializes `/autotune`. `dtk
ui` itself takes **no pipeline lock** and never runs the pipeline in-process.

Routes (all token-guarded): `GET /` (shell HTML), `GET /api/stats/<name>?window=`
(**one metric's overview row — the unit the page actually loads**),
`GET /api/overview?window=` (the same rows in one monolithic payload, kept for
programmatic use), `GET /metric/<name>?window=` (the detail overlay),
`GET /api/jobs` / `GET /api/job/<id>?offset=` (job listing + paged,
**absolute-offset** log lines — a job more verbose than the line cap keeps
streaming), `GET /api/clean-preview/<name>` (**read-only** — what `dtk clean
--select <name>` would delete: the CLI dry-run's diff of stored
`detector_id`s / `alert_config_id`s against the ids the current config
produces, as structured JSON for the confirm strip; derives **strictly**, so
an underivable config 400s instead of presenting everything as stale), and
`POST /api/run` / `/api/autotune` / `/api/unlock` / `/api/clean` (spawns the
real `dtk clean --select <metric> --execute`; per-metric, name validated
against the session like `/api/tune`; both `/api/clean` and the preview refuse
while a tuner for that metric is open — its Apply rewrites the YAML the
spawned clean re-reads — the same guard metric update/delete carry) /
`/api/tune` / `/api/job/<id>/stop` — plus the metric-management routes:
`GET /api/metrics` (the refreshed boot-shaped session list),
`GET /api/metric-source/<name>` (raw YAML text for the editor, plus the
parsed mapping `data` / `parse_error` that seed the Builder tab — a broken
file degrades to `data: null` + the message, so the editor opens YAML-only
with the Builder tab disabled), `POST /api/metric-parse` (validate draft text
→ parsed mapping; powers the Builder⇄YAML tab sync and the live-validation
chip — pure CPU, **no `db_lock`**, no filesystem), `POST /api/osi-inspect` /
`/api/osi-import` (the Builder's "From OSI" sub-tab: summarize a pasted OSI
model, then compile one metric via the **same** `import_osi_metric` path as
`dtk osi import`), and `POST /api/metric-create` / `/api/metric/<name>/update`
/ `/api/metric/<name>/delete`.

**Metric management is file-only and mirrors `dtk tune`'s write discipline.**
`metric_files.py` is the mutation seam: every mutation validates the **raw
YAML text** through `MetricConfig` **plus** a deep detector-params check
(constructing each factory-known detector, so a bad `window_size` fails at
save, not at the next run) *before touching the filesystem*; update/delete
first **archive the previous file verbatim** under
`metrics/.history/<metric>/` (`…-<stamp>.yml` / `…-<stamp>-deleted.yml` — the
same discovery-excluded archive `dtk tune`'s Apply writes). The editor is
**two tabs over one draft**: a **Builder** form (`metric-form.ts`) and the
raw **YAML** textarea (kept for experts who paste whole configs). The server
side stays text-in: whatever text the active tab holds is what gets posted
and validated; a YAML-tab save lands on disk verbatim, comments intact
(normalized only to end with a newline), while a Builder save posts a
**deterministic client-side re-emit** (`yaml-emit.ts`, a minimal
provably-round-trip-safe emitter — no YAML lib in the bundle) that **drops
hand-written comments** (the archive keeps the previous file; the editor
warns when the source has any). The Builder's invariant is
**modeled-fields-plus-verbatim-passthrough**: it renders the config's main
knobs as controls (basics — including `source_profile` as a second profile
picker, so a **hybrid** metric is creatable in the browser and a source-only
backend has a home in the form —, schedule/loading, seasonality, minimal detector
rows — type + 1–2 key params, fine-tuning deferred to `dtk tune` —,
lineage — none / measure + `slice` pair rows / ratio; `seedLineage` returns `null` for
any other shape, which then stays in the preserved extras and locks the section —,
alerting — the rule + channels + `suppress_until`, with `timezone`, `links`
(a `{label: url}` pair-row editor), `cooldown_reset_on_recovery`,
`min_detectors`, the fraction pair, mentions and `dashboard_url` under
Advanced —, `ai_context`; SQL in a hand-rolled syntax-highlighted pane,
`sql-editor.ts`; `query_file` shown read-only, never inlined) and carries
every unmodeled key (`autotune:`, `tables:`, `false_alert_budget`, the four
`template_*` message bodies — multi-line text that belongs in the YAML tab —,
unknown detector types/params, a >1-entry alerting list) through untouched,
surfaced in a "Preserved fields" list. Tab sync goes through the server-side parse seam
`metric_files.parse_metric_mapping` (validated config **plus** the raw
unwrapped mapping — only the keys the file sets, no pydantic defaults) via
`POST /api/metric-parse`: leaving an edited YAML tab must parse (blocked on
error), leaving an edited Builder re-emits; the same route backs the
debounced live-validation chip. While the YAML tab still holds the form's
own representation (nothing hand-typed since the views last agreed), the
chip and Save reuse the Builder's client-side issue list — the same friendly
"name is required" in both tabs instead of a raw pydantic 400 on the form's
own re-emit; genuinely hand-edited YAML gets the server verdict, collapsed
to one `field — reason` line (`summarizeParseError`, full text in the
tooltip). The Builder's channel/profile pickers are
seeded from the boot payload's `form_meta` (`build_form_meta(profiles_config)`
in `server.py` — channel **names + types and profile names only, never
channel configs/secrets**). After a create, a **next-steps strip** closes the
loop: **Load & detect** spawns `dtk run --steps load,detect` for just that
metric (deliberately no alert step, so an untuned config can't spam a
channel); when the job succeeds, **Open tune** unlocks and opens the tune
cockpit on the loaded series. Saves carry an optimistic-concurrency `digest`
(from `GET /api/metric-source`, `text_digest`): a stale editor — opened
before a `dtk tune` Apply or another tab's save — is refused instead of
silently clobbering the newer config. Name uniqueness is enforced
against the **whole** `metrics/` tree (not just the session's selector), a
created metric joins the session list even when it wouldn't match the boot
`--select`, delete requires the client to **echo the metric name**
(`{"confirm": <name>}` — the server-side half of the UI's confirmation
dialog), and Save/Delete are refused while a `dtk tune` job for that metric
is running (its Apply would race the edit). The CRUD handlers replace the
in-memory `srv.metrics` list under `db_lock` and reply with the refreshed
`metric_entries(...)` list so the page re-syncs in the same round trip.
Deleting or renaming never touches the database — orphaned `_dtk_*` rows
wait for `dtk clean`, and the archived YAML makes either reversible by hand.

**The overview loads incrementally and reads only the current config's
detector ids.** The page renders the table instantly from the boot metric
list, then fetches `GET /api/stats/<name>` per metric a few at a time (an
`n/N` progress chip while loading) — a monolithic all-metrics request on a
production-sized project takes minutes and gets aborted by the browser as
"Failed to fetch" while the page spins. Per metric, `overview.py` derives the
**currently-configured** detector ids exactly the way the detect step does
(`get_algorithm_params` + seasonality → `DetectorFactory.create_from_config` →
`get_detector_id`, `_configured_detector_ids`) and loads only those ids'
window rows: every retune/autotune leaves the superseded generation's rows in
`_dtk_detections` forever, so an unfiltered read returns one row-set per
historical config — N× the transfer volume *and* replayed quorums mixing live
and dead configs (inflating alert counts a real run would never produce). No
derivable ids (no detectors configured / factory rejects one) → unfiltered
fallback. This is a deliberate semantic difference from the report, which
shows *what actually ran* (every stored detector id in its window). The same
derivation (now the shared `DetectorFactory.detector_id_for_config`, also
behind `dtk clean`'s drift diff) feeds each row's **`stale_detectors`** count
(stored ids the current config no longer produces — an amber `N stale` chip
next to the metric name; `null` when underivable, never "all stale"), so the
leftover generations are visible before opening the detail. The detail
overlay's **Clean stale** button closes the loop: `GET /api/clean-preview`
counts → an inline confirm strip → `POST /api/clean` spawns the real
`dtk clean --select <metric> --execute` as a `clean` pipeline job → on
success the report iframe reloads (only current-config series remain) and the
row's stats re-fetch drops the chip.

**Pipeline actions are real subprocesses.** `jobs.py` (`JobManager`/`Job`)
spawns `[sys.executable, "-m", "detectkit.cli.main", "run", ...]` (and
`autotune`/`unlock`/`clean`/`tune`) — never an in-process call — pumping merged
stdout/stderr into a capped per-job line buffer a client pages through. Each
spawned command takes its **own** pipeline lock exactly as if typed into a
terminal; `dtk ui` adds no new locking or mutation path, only a UI over the
existing one. `--profile`, when given to `dtk ui`, is forwarded to every
spawned command. **Only one `run`/`autotune`/`unlock`/`clean` job runs at a
time** (`JobManager.pipeline_active()`, checked before spawning), since a live
pipeline lock and DB connection already make a second one fail loudly;
**`dtk tune` jobs are the deliberate exception** — several run concurrently
(one per metric being tuned), since each opens its own isolated, lock-free
tuning server. `POST /api/tune` blocks briefly
(`wait_for_line`/`tune_url_timeout`) for the spawned `dtk tune`'s
`Tuner: <url>` echo before replying with that URL for the client to open in a
new tab; a process that exits or times out first is killed and the request
fails with the captured output tail.

**The headline is label-free** (`control/health.py`, RFC 0001 phase 4 / RFC 0003
phase 3).
- **Row fields.** `_fill_stats` replays with `track_resolution=True`: the pure
  replay adds `resolved` markers where an open alert would recover, even with
  `notify_on_recovery` off, without touching cooldown state or any other event.
  `alert_activity` turns anomaly → recovery/resolved spans into `alerts.open`,
  `time_in_alert` (union across configs) and `longest_quiet_days`.
  `metric_health` picks one precedence-ordered status with a reason: disabled →
  error → no_data → stale → alerting → noisy (> 3/week or > 15 % in alert) →
  quiet → ok. Staleness nets out the newest bucket's own length as well as
  `loading_delay` (v0.104.4; ui `format.ts` `effectiveLagSeconds` is the same rule).
- **The page.** `ui.ts`' tiles lead with Alerting now / Alerts a week / Noisy /
  Quiet / Stale, and the table's **In alert** and **Status** columns replace
  Rate / Quality. Labeled recall/FDR become secondary: a second line in the
  Status cell, and tiles that appear only when labels exist.
- **MCP.** `get_project_status` adds a per-status `health` summary, and
  `get_metric_status` carries the same row fields.

**The overview reuses the report's replay seam, not a new one.**
`overview.py` (`build_overview_payload`) computes alert counts the way
`reporting/builder.py` does: via the pure `AlertOrchestrator.replay(...)`, so
the numbers match what the pipeline would actually have alerted rather than a
separate approximation. The per-alert-config replay loop is factored out of
`build_report_payload` into a public `builder.replay_alert_events(...)` used
by both callers (alongside making `_record_from_row` public as
`record_from_row`) instead of being duplicated. Each metric's stats compute
**inside a per-metric try/except**, so one metric's failure (a bad
connection, a missing table) surfaces as an `error` field on that row
without breaking the rest of the payload. Quality (recall / false-alert
rate / reviewed) stays **labels-optional**: populated only when
`incidents/<metric>/` has a labels file (the same `autotune/labels.py`
helpers `dtk tune` uses), matched on alert-streak-span overlap exactly like
the `dtk tune` cockpit's metrics bar — a metric with no labels just omits the
field. Each row also carries the resolved `loading_delay_seconds` (metric →
project → 0); the frontend nets it out of `lag_seconds` before judging
freshness, so a metric with a deliberately configured `loading_delay` doesn't
read as perpetually stale. Window presets (`24h`/`7d`/`30d`/`90d`) map to `now - N days`; `all`
bounds each metric to its most recent `MAX_STAT_POINTS` (20,000) points so a
years-long, fine-grained metric can't melt the browser or the database.
`GET /metric/<name>` reuses `build_report_payload` / `render_report_html`
**verbatim** — the same functions `dtk run --report` calls — so the detail
overlay is the identical report, not a rebuilt one.

The frontend (`website/src/scripts/ui/ui.ts` → the committed
`detectkit/ui/assets/ui.js`, built by `website/scripts/gen-ui-bundle.mjs`) is
self-contained like `report.ts`/`tune.ts`: no ESM exports, assigns
`window.__DTK_UI__`, ships in the wheel, and must be regenerated when the
renderer TS changes — the same generated-asset discipline as
`report.js`/`tune.js`. `html.py` (`render_ui_html`) mirrors `tuning/html.py`:
it inlines the bundle plus a small boot payload (project name, initial
window, the metric list, `form_meta`) into one page — the overview/detail/job
data itself is fetched by the page over the routes above, not baked in
(unlike `dtk tune`'s payload, which bakes the whole series so the client can
recompute with no round trip).

**Light and dark (v0.95.0, RFC 0004 phase 1).** The page, the tune cockpit and
the report share one theme: `html.py` inlines `reporting/theme.py`'s
`theme_head()` (the generated `tokens.css` + the pre-paint boot script) and
`style.ts` holds no palette, only `var(--…)` tokens. The header carries the
**Auto / Light / Dark** toggle; the choice lives in `localStorage['dtk-theme']`.
The detail overlay's report iframe has no toggle of its own and follows the parent
through the `storage` event. Logs and the YAML/SQL editors stay on the always-dark
`--term-*` surfaces; status text uses `--st-*-text`. Sparklines (`spark.ts`)
remember their last data and repaint on `dtk-themechange`. The token rules are in
the design rule (`.claude/rules/design.md`).

**The header's brand** (`.dtk-ui-brand-home`, v0.103.1) is a link to the Overview: a
plain click calls `goTo('overview')`, its `href` (the address minus `view`/`metric`/`tab`/
`incident`/`blips`, refreshed on hover and focus) serves a new-tab click; the project
`<select>` sits outside it.

**Four places (v0.96.0, RFC 0004 phase 2a).** The header nav is **Overview ·
Incidents · Relations · Activity** (`places.ts`); each place opens with an `<h1>` and
one purpose sentence (`buildPlaceHeading`). The place lives in `?view=` and the old
names (`metrics` / `events` / `groups` / `families` / `audit`) open their replacement
(`placeFromQuery`), so old links work; Relations keeps its tab in `?tab=`, Incidents
its blip toggle in `?blips=1`. **Incidents** (`incidents.ts`) merges the old Events and
Groups views: one day-grouped table (status, what broke with each member's deviation,
started, lasted, sent) whose rows open in place into three numbered sections (how far
each metric moved, what happened in order — steps with a *why* line, built from the
event detail plus its alert groups —, unusual at the same time). **Relations**
(`relations.ts`) is the rebuilt Families view, as tabs (lineage rule). **Activity**
(`activity.ts`) shows running jobs, the finished jobs (a local `dtk ui` keeps them in
memory for the session) and, with `canAudit`, the audit log; it polls `/api/jobs`
while open. Activity is hidden when the viewer can neither run nor audit. Content is
`max-width: 1280px`.

**The time range (v0.97.0, RFC 0004 phase 2b).** One `TimeRange` (`ui/range.ts`:
`all` | `last` N seconds | `abs` start + end-or-now) drives the reads, the address
and the words. `windowText` turns it into the server's window grammar, `toQuery` /
`fromQuery` into `?from=&to=` (`from=now-7d`, or UTC minutes; an old `?window=` still
opens), `rangeLabel` into the button's words. `buildRangeControl` (‹ › shift by the
range's own length, Zoom out doubles it, Live / Go live, the popover with quick ranges,
the context row, a text field, From / To, the last three ranges in
`localStorage['dtk-ranges']`) sits in the `.dtk-place-bar` beside the place heading and
hides on Relations and Activity. `ui.ts` `applyRange` keeps `state.range` and
`state.windowPreset` (its window text) in step, rewrites the address, resets the
incidents and reloads; a live range reloads every minute while visible (the overview
softly, keeping its rows; Incidents only with no row open).
Since v0.103.2 the minute tick first reads `queries.metric_activity` (`/api/activity`,
`/api/v1/…/activity`: each in-scope metric's latest `_dtk_tasks.updated_at`, ISO) and
reloads only when a stamp moved since the last look (`movedSinceLastLook`; the baseline is
read at boot): the overview re-reads just those rows (`loadOverview(true, only)`), the
metric page only if its own metric moved, Incidents if anything moved. An unreadable
activity read falls back to the old reload. A non-soft reload keeps each row's last values with
`refreshing: true` (`.dtk-ui-row.refreshing`, dimmed) instead of `buildPendingRow`; the
metric tiles dim the same way (`.dtk-mp-refreshing`) and the Incidents list stays, dimmed,
with `· refreshing…` in its count while `incState.loading` (v0.104.0). On `dtk serve` with the overview
cache every range reads from it (v0.104.1; any window `parse_window` takes), the minute
tick leaves the overview to the cache's poll (`cachedPollWindow`), and
`loadCachedOverview` keeps the old rows dimmed too. `rangeLabel` says a range that ends
now in words only (`Last 7 days`, `Today`, `Yesterday`); `rangeSpan` (the button's
`title`) gives the exact UTC span.
**Server side** — `control/time_range.py` `parse_window(text, now)` is the one grammar
(`all`, `<n>min|h|d|w`, `<ISO>..<ISO|now>`, naive UTC, ≤ 3660 days); `_require_window`,
`build_metric_row` / `build_overview_payload`, `report_window`, `list_alert_groups`
(`last_activity_at ≥ start`, `opened_at ≤ end`), `dtk ui --window` and the serve page
all use it. `_resolve_metric_window` caps the end at `min(last datapoint, range end)`;
`_event_episodes` passes `window_end` only when the range reaches the metric's newest
point, so an episode cut by a past range is never `open`.

**Pages (v0.99.0, RFC 0004 2c + phases 3–4).** `ui.ts` keeps a `Page` state (place /
metric / incident) routed from the address — `?metric=<m>&tab=…` (`metric-page.ts`),
`?incident=<id>` (`incident-page.ts`) — with `pushState` and a `popstate` `route()`;
leaving a page clears those keys, and a dirty Settings editor or tune session asks first.
- **Metric page** (`buildMetricPage`): tabs Chart · Tune · Settings · Incidents ·
  History. Chart mounts `report.ts` `renderReport(payload, el, {embedded, view, onView})`
  over `GET /api/report/<m>` (`queries.metric_report_payload`, JSON-safe) loaded at 3×
  the range; a user zoom/pan (debounced, `userMoved`) calls `onView` → `applyRange`, so
  the chart and the range control are one state. Tune mounts `renderTune` (tuning rule).
  Settings mounts the editor **inline** (`MetricEditorSeed.inline`: no backdrop/✕, a
  save keeps it open; `dirty` seeds a prefilled change). A viewer (no `mountEditor`: a
  read-only `dtk serve`, a reader role) gets `readOnlySettings`: the same Builder,
  `buildReadOnlyMetricForm` (`metric-form.ts`: every control disabled, add/remove/compile
  buttons hidden, placeholders cleared, inert callbacks), seeded from the source route's
  `data`, with a Form · YAML switch; a file that doesn't parse opens on the YAML.
  `deps.formMeta` gives it the channel and profile names. The Chart tab asks for the
  payload without events (`?events=0` / `events=false`) and then `fetchReportEvents`
  (`/api/report-events/<m>`, `/api/v1/…/report-events`, `metric_report_events_payload`)
  fills the report's events slot through `ReportHandle.setEvents` (v0.103.0: the events
  line scans the whole project and held the chart ~4 s). A live chart zoom sets a
  `last` range rounded by `range.ts` `readableSeconds` (whole days from 2 d, hours from
  2 h); `durationWords` reads an odd length as `~N days`. The report chart zooms only on
  Ctrl/⌘ + wheel (a pinch is a ctrl-wheel; a plain wheel scrolls the page and flashes
  `.dtk-wheel-hint`), and the page clamps `onView` to the loaded (`widened`) bounds, so a
  zoom never triggers a reload (v0.103.2: each reload loads 3× the range, so an unclamped
  zoom-out cascaded to a year); a reload past the loaded history keeps the old chart,
  dimmed (`.dtk-mp-reloading`). `metric_source` adds
  `query_file_text` (`_query_file_text`: the `query_file`'s SQL when it resolves inside
  the project root, ≤ 256 KB, else `null`), which the read-only form shows in the SQL
  pane instead of the "edit it on disk" note (`buildQueryPane`'s `fileSqlText`).
  History = `queries.metric_history` / `metric_history_file` (only files directly in
  `metrics/.history/<m>/` or `incidents/<m>/`, else `NotFoundError`). The range control
  hides on Tune / Settings / History. Row Tune / Edit open those tabs; the old detail
  overlay and the `dtk tune` spawn from the row are gone (`/api/tune` still exists).
- **Watched by** (`control/describe.py` `describe_metric(config, delay)` →
  `{short, lines[{key,text,cfg}]}`): Expected value / Hard limits / Alerts when / Data
  and delivery. `metric_entries` carries it as `watch` (+ `description`, `measure`); the
  table's column shows `short` + "every <interval>", the row chevron opens the lines.
- **Incident page**: §1 an SVG of each member's gap from its band centre
  (`queries.event_deviation`: (value − centre)/|centre| from the first configured
  detector, padded max(3×span, 24 intervals), the replayed alert times), §2 the
  ordered steps (`incidents.ts` `steps`), §3 unconnected neighbours with *Open that
  incident* and, for editors when the incident has a lineage family and the neighbour
  declares none, *Add to the … family* — opens its Settings with `lineage: measure:`
  prefilled (a proposal on `dtk serve` `pr` mode).
- **Class names are per bundle.** The ui bundle mounts the tune cockpit and the report in
  the same document, and their injected stylesheets stay after a tab switch, so a class
  name may mean one thing only: the cockpit's incident-label list is `dtk-tlab-*`
  (v0.102.0; as `dtk-inc-row {display:flex}` it turned the Incidents table's rows into
  one stacked column after the Tune tab had been opened). Tab bars that scroll sideways
  (`.dtk-mp-tabs`, the narrow `.dtk-ui-nav`) hide their scrollbar and keep the underline
  inside (`bottom:0`): a 1 px overflow showed a classic Windows scrollbar's arrows.
- **Phone + PWA** (`page-style.ts`, ≤ 720 px): a fixed bottom dock with icons, card
  rows, one scrolling tag row, 44 px targets, safe-area insets. `html.py` adds the
  manifest link, `apple-touch-icon`, `theme-color` (light/dark) and `viewport-fit=cover`;
  `manifest_json` / `icon_bytes` serve `ui/assets/icon-{192,512}.png` (generated by
  `make-bot-icon.mjs`). On `dtk ui` the icons are the only token-free routes
  (`_PUBLIC_PATHS`); the manifest carries the token in `start_url`.
  The manifest link has `crossorigin="use-credentials"` (v0.104.3): a browser fetches
  `<link rel="manifest">` **without cookies** otherwise, and behind a cookie sign-in
  proxy (oauth2-proxy in front of `dtk serve`) that request is 302'd to the login page —
  `no-manifest`, no Install. `dtk serve`'s manifest passes `scope` = its start URL
  `/ui/<p>` (no slash): the default `./` resolves to `/ui/<p>/`, which the start URL is
  outside of, and Chrome drops the scope. Verified in full Chromium (not
  `headless_shell`, which never evaluates installability) with
  `Page.getInstallabilityErrors` behind a cookie gate: `[]` with the fix, `no-manifest`
  without. No service worker (RFC 0004): Chrome no longer requires one to install.
- **Routes** (`ui/server.py`): `GET /api/report/<m>`, `/api/history/<m>`,
  `/api/history-file/<m>?file=`, `/api/tune-payload/<m>`, `/api/event/<id>/deviation`,
  `/manifest.webmanifest`, `/icon-*.png`; `POST /api/tune/<m>/{apply,labels,autotune}`.
  Tests: `tests/unit/test_web_pages.py`.

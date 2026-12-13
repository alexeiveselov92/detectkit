---
paths:
  - "detectkit/tuning/**"
  - "detectkit/cli/commands/tune.py"
  - "website/src/scripts/report/tune.ts"
  - "website/src/scripts/report/tune/**"
  - "website/src/scripts/demo/**"
  - "website/src/scripts/playground/**"
  - "website/src/pages/playground.astro"
  - "website/scripts/gen-tune-bundle.mjs"
  - "tests/unit/test_tune*"
  - "tests/unit/test_review*"
  - "docs/guides/tuning.md"
---

# Architecture — manual tuning and the playground

> Part of the contributor context, split out of the always-loaded core [architecture.md](../architecture.md). Claude Code loads this file when a session touches a matching path (`paths:` above). Facts about this area land **here**, never in the core. Keep it under 40 000 characters (`wc -m`).

## Manual tuning (`dtk tune`)

`detectkit/tuning/` is the **human-in-the-loop sibling of `dtk autotune`**,
invoked by `dtk tune --select <metric>` (`cli/commands/tune.py`). Where autotune
searches automatically and writes a *new* `__tuned_<id>.yml` (never touching the
original), `dtk tune` opens an interactive browser view of the metric's **real**
persisted series, lets the user turn the detector's knobs and watch the band
recompute live, then writes the chosen config **back into the metric YAML in
place**. The two are complementary optimization paths; both share the
validate-before-write discipline and operate on the already-loaded
`_dtk_datapoints`.

The interactive recompute reuses the **same** framework-free TypeScript detector
port (`website/src/scripts/demo/detector.ts`) + chart (`demo/chart.ts`), fed the
real series. (The website playground now runs this **whole** cockpit renderer on a
*synthetic* series instead — see "The website playground" below.) So
unlike the read-only `--report` (which replays *stored* detections),
`dtk tune` recomputes detections client-side as the user moves a slider, with no
DB round-trip. The renderer (`website/src/scripts/report/tune.ts`, the
composition root — its state-free helpers (types, protocol, DOM controls,
config-text, formatters, styles, the worker client, the quality metrics) live in
`website/src/scripts/report/tune/`) is bundled to the committed
`detectkit/tuning/assets/tune.js` by `website/scripts/gen-tune-bundle.mjs` and
ships in the wheel — regenerate it when the renderer TS changes; the detector
port is the parity-checked
(`npm run check:demo-parity`) shared core. `demo/chart.ts` exposes an **opt-in
`navigable` mode** (a `ChartOptions` flag off by default): when set,
the chart gains mouse-wheel zoom, drag-to-pan, double-click reset and a bottom
**navigator strip** (full series + current-view window + alert ticks + an adaptive
time axis). `dtk tune` (and the website playground, which now runs this cockpit)
turns it on so a dense metric can be zoomed region-by-region to inspect alert
quality; the chart's other rendering is unchanged when the flag is off. On top of the chart, `tune.ts` adds a
**"Points shown" trim slider** (re-slices the active series to the most-recent N
points and re-posts to the worker, so recompute — cost ∝ points × window — speeds
up; view-only, never written), a **legend**, per-control **ⓘ tooltips**, a
recompute **spinner**, and a **per-column seasonality group** selector that emits
the full `seasonality_components` `string[][]` (columns in one group are conjoined,
separate groups apply independent corrections). Beside it (only when the metric
has seasonality columns) a **`min_samples_per_group`** knob controls how many
same-key points the window must hold before a group earns its own band — seeded
from the config (honoring a non-default value, no longer pinned to the per-type
default), clamped to the active detector's floor (IQR 4), and reset to the type
default on a detector switch like the threshold knob. It exists because shrinking
**Points shown** / **Window size** can silently drop a group below the fill
threshold (`window_size < min_samples_per_group × distinct_keys`), so the band
falls back to global and widens for a reason that isn't the window itself; the
under-window warning (`updateSeasonWarn`) now names lowering this knob as the
alternative to widening the window. It is a manual lever only — `dtk autotune`
still holds `min_samples_per_group` at the class default and steers group-fill
through `window_size` / `seasonal_fill_window`. The detector picker also offers
**Manual** (`manual_bounds`): selecting it swaps the windowed knobs for **lower /
upper bound** sliders ranged over the real value domain (seeded from the metric's
bounds, else the data p5/p95), recomputed by the same parity-checked detector port
(`runManualBounds`, a stateless branch of `runDetector`). A **Direction** control
(`both / up / down`) is a worker-side *view filter* — it drops anomalies of the
other direction from the dots **and** the alert tally without touching the band —
seeded from the metric's alerting `direction` (multi-detector `same` → `any`). The
window-size and half-life sliders echo their wall-clock span next to the point
count.

**Warm-up honesty.** Each recompute posts both the clamped `eff`
(`effectiveStartIndex`, capped to the shown series length) and the un-clamped
`need` (`warmupRequirement` in `demo/detector.ts` — kept equal to the Python
`get_context_size`), so the HUD's warm-up stat reports the true context
requirement instead of one silently capped to the shown length. The band and
anomaly dots are drawn **wherever the detector actually scores** — `chart.ts`'s
corridor/center/dots start from the first scored point (`scoredRuns(scored, 0)`
+ the dot loop from `0`), not from `eff` — so the cockpit shows the same band the
pipeline persists and a Grafana view displays. The `eff` warm-up zone is only
**dimmed as a cold-start marker** (`drawWarmupOverlay`'s divider), never erased.
This fixes the reported autoreg confusion where a metric whose shown window was
shorter than `2·window+lags` rendered a **blank** chart even though the detector
had already scored hundreds of points (autoreg ignores seasonality, so the wide
warm-up — not the seasonal grouping — was the real cause). The inline
`warmupWarn` now fires **only** when the detector scored *nothing at all* in the
shown window (window below `min_samples`, too little shown history, or gaps
spanning the view), naming the concrete fixes (raise Window size / Points shown,
lower Lags/`min_samples`, turn Stabilization off); `drawFullWarmupOverlay` dims
the plot only in that truly-blank case (`runs.length === 0`). The Window-size
slider's explore cap is now a uniform half-of-shown for every detector type
(`windowReachFor(shown)`) — the old clamp-aware autoreg tightening is gone, since
the band no longer disappears when the warm-up exceeds the view.
`seed_detector_params` seeds `window_size` per type (`_WINDOW_SIZE_DEFAULT`,
autoreg 200) so a bare `type: autoreg` config opens at its real default, not the
windowed template's 100. `warmupRequirement` still mirrors
`get_context_size` on both branches (the windowed `+window_size` clamp term
included), so `need` stays an honest context figure — the TS/Python parity the
`check-tune-worker` test locks in.

**The cockpit — chart-windshield + a mode-aware control rail.** `tune.ts` drives a
**single** chart (the shared `demo/chart.ts` with `labeling:true` + a `mode`): the
old detector and labeler charts are merged onto one canvas that fills the screen as
the windshield. The live **metrics ride pinned in a HUD strip over the chart** (the
speedometer — always in view across every mode), and every control lives in an
**always-visible right-hand rail** (`.dtk-tune-rail`) with its own scroll, so you
turn a knob and watch the band change with no scrolling and no gaze-drop to a dock
below; a `ResizeObserver` on the chart box re-fits the canvas when the rail
collapses (the slim `.dtk-rail-open` tab brings it back). The rail is
**mode-partitioned** — `setUiMode(md: UiMode)` shows only the current mode's group
(`.dtk-rail-group`) and renames the rail header: the detector knobs + the
effective-config echo + **Apply** (the last two in the `.dtk-tune-railfoot`; the
echo is collapsed by default) in **Tune**, the verdict actions in **Review**, the
capture tools + incident list + **Save incidents** in **Label**, the **Run
autotune** button + winner/decision-log in **Autotune** (the `.dtk-tune-railfoot`
also rides in Autotune, so the searched config can be Applied in place) — never
every control at once. Two **always-visible common groups**
sandwich the per-mode group (never toggled by `setUiMode`): `topCommon` (the
**Points shown** data-window trim) above it and `alertCommon` (the alert rule —
**direction** + **consecutive anomalies** + the fraction pair **anomaly
window / min share** (off below 2 points ⇒ legacy consecutive-only; the worker's
`shareFireRuns` replays it with pipeline semantics — latest-point gate, missing
slots in the denominator only — and OR-merges the fires with the consecutive
rule's, deduped per fire point; Apply writes the pair into the first alerting
block or removes both, never a half-pair) — plus the **y = 0** view toggle) below
it, since those shape the band / the reviewed alerts / the recall+FDR in every
mode. The **mode switch** lives in the HUD. `UiMode = ChartMode | 'autotune'`: the
chart itself only knows the three **layer**-modes (`ChartMode = tune | review |
label`), so `setUiMode` maps `'autotune' → chart.setMode('tune')` (the Autotune
panel leads with the band, like Tune — it adds a rail panel, not a new chart layer
set). `chart.setMode` decides which visual LAYERS are full/dimmed/hidden and which
interactions are armed, generalizing the old ad-hoc `runs = labeling ? [] : …`
band-suppression into a per-layer table:

| layer | `tune` (+ `autotune`) | `review` | `label` |
|---|---|---|---|
| band fill + center | full | ghost (~0.3) | hidden |
| anomaly dots | full | dim | dim (lasso target) |
| alert markers | full | full (subject) | dim |
| incident spans | dim, read-only | dim, read-only | full, **editable** |
| capture tools (threshold/lasso) | — | — | armed |
| hover window | on | — | — |

Layers are dimmed by scaling base alpha (not removed), so the non-active job recedes
to locatable context instead of competing for pixels. A non-labeling chart (the
landing demo) has no `mode` and always renders the `tune` layer set — i.e. exactly
as before.

In **Label** mode you mark incidents (drag a span, edges/middle, ✕/Delete; lasso the
anomaly cloud; threshold-capture). In **Review** mode the alerts lead and you
**confirm each fired alert**: clicking its marker cycles the verdict un-reviewed →
valid → false (chart-side `hitAlert` + `onAlertReviewChange`; the chart is stateless
about reviews, reading the verdict from the marker's `kind` —
`anomaly`/`anomaly-validated`/`anomaly-false`, colored red/green/slate via the
`drawAlertMarkers` color closure). `tune.ts` stores verdicts by **streak span**
(`reviews[]`, re-bound to the moved alerts by overlap on each recompute) and rebuilds
the alert `kind`s. **Confirming an alert valid IS marking an incident** there: a valid
verdict is the user asserting a real incident happened in that span, so it is a
first-class **ground-truth incident** — `validatedSpans()` derives one per valid
review **from the stored verdict span** (NOT the current `lastFireSpans`, so a
confirmed incident stays scored even when the detector no longer fires there — then it
correctly registers as a recall *miss*). `validatedExtra()` drops any validated span
already covered by a hand-marked incident (overlap dedup); `groundTruth()` =
`incidents` ∪ `validatedExtra()` is what the **Marked-incidents list** and **Save**
read, so confirmed alerts appear in the list (a read-only "✓ confirmed alert" row
whose ✕ clears the verdict via `unconfirmAlert`) and are written as incidents on Save
(feeding the next supervised autotune) with no double-count after a Save→reopen.
**Deleting** a hand-marked incident (the chart's ✕ handle / **Delete** key, or the
list's ✕) **retracts any confirmed-valid verdict it overlapped** (`retractConfirmationFor`,
mirroring `unconfirmAlert`), so the incident is fully removed instead of the hidden
verdict **resurfacing** as its own "✓ confirmed alert" row — i.e. the chart-✕ and
list-✕ delete paths stay in lockstep and a deleted incident never appears to *turn
into* a confirmed alert (the chart threads the removed span to the cockpit via
`onIncidentsChange(incidents, removed)`). Explicit `false` verdicts and confirmed
alerts that don't overlap the deleted span are left alone. The
live metrics build the **same** union but **window-filter first** and dedup the
confirmed spans against only the in-window incidents (not the full set), so trimming a
hand-marked incident out of the active window can't silently drop an overlapping
in-window confirmed span from recall. A `false` verdict stays
a false alarm. A **Confirm all unreviewed valid** button does the lot; the metrics bar
gains a **reviewed N/M** chip; verdicts persist as an `alert_reviews:` metadata block
(`autotune/labels.py` parses it like `capture_windows`; autotune ignores it).

A prominent **metrics bar** recomputes as you tune from the worker's fired-alert
**streak spans** vs `groundTruth()` (marked incidents **+** confirmed-valid alerts,
overlap-deduped): **incident
catch rate (recall)** = incidents whose span **overlaps** an alert's anomaly streak /
total, and **false-alert rate (FDR)** = alerts whose streak overlaps no incident and
aren't confirmed valid / total (shown as `%` and "≈1 in N false", kept to one decimal
below 10 so a mostly-false rate doesn't round to a misleading "1 in 1"). An optional
**false-alert budget** — `false_alert_budget` resolved metric → project → built-in
`0.5` (`DEFAULT_FALSE_ALERT_BUDGET`), baked into the payload — gently marks the
false-alert chip (`▲ over N% budget`) when the FDR exceeds it; it is tuning-only
(labeling stays optional, the pipeline is untouched). Matching on
the whole streak span (not just the fire instant, which lands `consecutive-1` intervals
into the streak) is the recall-undercount fix: `tune.worker.ts` returns a `fireSpans`
array (the maximal grid-adjacent flagged run per fire) alongside `fires`, and
`computeQuality` overlaps those. Only incidents overlapping the **loaded (possibly
trimmed) series** are scored, so an out-of-window label can't mechanically drag recall
down. Two capture tools are armed only in **Label** mode (mutually exclusive, toggled
from the Label panel of the rail): **Threshold
capture** (behind `setThresholdMode` +
an `onThresholdChange` callback) grabs every contiguous run of points on the chosen
side of a horizontal line in one click — click/value sets the line, a horizontal
plot drag paints a capture window (else the current view), `applyThreshold` merges
the runs into incidents (each **padded half an interval each side** so a single
matching point becomes a full-interval incident the fired alert lands inside); the
painted window persists as `capture_windows` in the
saved labels and re-seeds via `setCaptureWindow` on reopen (pure metadata —
autotune ignores it). **Lasso anomalies** (behind `setLassoMode` + an
`onLassoChange` callback) draws a freeform loop and turns the enclosed **anomaly
dots** into incidents — each grid-adjacent run, bridging gaps up to
`consecutive_anomalies`, becomes one span padded half an interval each side (a lone
anomaly ⇒ one full-interval incident; a separate burst in the loop ⇒ its own
incident). **Save incidents** POSTs to the server's `/labels` endpoint,
which writes a versioned `incidents/<metric>/<…>.yml` — the **same store
`dtk autotune` reads**, so a labeling round here also feeds the next supervised
autotune; the command seeds the labeler (incidents **and** capture windows) from
the newest file in that directory on open, and `build_tune_payload` **anchors the
(still budget-sized) loaded window on the seeded incidents** — ending it just past
the *latest* incident rather than at the last datapoint — so they render and count
without a single old outlier incident dragging the whole history in (which would
blow the recompute budget and hang the page); incidents older than the bounded
window stay list-only and are excluded from the live metrics. The whole labels stack (schema, validation, versioned filenames) is shared
with `dtk autotune` via `autotune/labels.py` (`parse_incident_labels`,
`incidents_to_display`, `newest_labels_file`, `versioned_labels_path`), which is
also the store `dtk autotune` auto-discovers. A **y = 0
reference line** toggle (shared chart `showZeroLine` + `setZeroLine`, also on
`dtk run --report`) draws a horizontal line at zero and folds 0 into the scale, for
real-valued metrics best read relative to zero. All these chart additions default
off, so the landing playground is untouched.

Three pure-ish pieces + a server:

- `payload.build_tune_payload(...)` reads `_dtk_datapoints` and bakes the **raw
  gap-filled series + per-point seasonality keys + the metric's current detector
  config (camelCased to seed the controls, including any `manual_bounds` lower/upper)
  + the alert `consecutive_anomalies` and seeded `direction` + seeded `incidents`
  and `capture_windows`** (newest `incidents/<metric>/` file → display dicts) into a
  JSON payload — plus, for a **multi-detector** metric, the **full `detectors`
  list** (`{index, type, tunable, seed, summary}` per configured detector) and the
  **`detector_index`** the cockpit opens on. The cockpit opens on the first
  **windowed** detector (mad/zscore/iqr) — the one you tune against a band —
  falling back to the first tunable one, then MAD defaults when none is tunable
  (`_choose_seed_index`); the picker can switch to any other tunable detector, and
  the non-tunable ones (`prophet`/`timesfm`) ride along read-only so the write-back
  can preserve them. Everything the client port needs to *recompute*. With seeded
  incidents it **anchors the budget-sized window on the incident region** (ending
  just past the latest incident via `_incident_span`, clamped to the first
  datapoint) so they render and score while the load stays bounded. It bakes **no** precomputed
  detection (the browser runs the detector itself). The detector seed is built by
  `seed_detector_params(type, params)` — the **same** snake→camel mapping the
  server uses to re-seed the controls from an autotune result, so the two paths
  produce an identical control state. `labels_save_url` and `autotune_url` (like
  `save_url`) are injected by the server.
- `html.render_tune_html(payload)` inlines `assets/tune.js` + the payload into one
  self-contained HTML page (mirrors `reporting/html_report.py`; assigns
  `window.__DTK_TUNE__`).
- `config_writer.apply_tuned_config(...)` is the **single mutation seam**: it
  validates each tuned detector through `DetectorFactory.create` **and** the whole
  body through `MetricConfig` *before touching the filesystem* (raising — writing
  nothing — on a bad/untunable config), then **archives the previous YAML verbatim**
  under `metrics/.history/<metric>/<stamp>.yml` (comments preserved; the history of
  chosen params is trackable), and only then re-emits the metric in place via
  `yaml.safe_dump` (PyYAML only — same no-round-trip-dep choice as
  `config_emitter.py`; the prepended `#`-header names what was updated vs preserved
  and points at the archive). It takes a **list of `TunedDetector(type, params,
  index)`** and **merges**: each rewrites only **its own slot** in the `detectors:`
  list; every detector the cockpit didn't touch — a `manual_bounds` floor, a
  `prophet`/`timesfm` detector (not even tunable), another windowed detector — is
  preserved **verbatim** (out-of-range/None index → append, so a metric with no
  tunable slot gains one without dropping the rest). Execution-only params
  (`start_time` / `batch_size`) on an edited slot are carried over from the old
  config (the constructor rejects them, so they're stripped for validation but
  re-emitted). This is the fix for the earlier bug where the whole list was
  overwritten with the single tuned detector — silently dropping the others and, on
  a `min_detectors >= 2` alert, permanently killing it. It optionally updates the
  first alerting block's `consecutive_anomalies` (it never invents alerting).
- `server.serve_tuner(...)` / `build_tune_server(...)` is the localhost write-back
  server: bound to `127.0.0.1:0`
  with a one-shot `secrets` token, serves the page, and handles **three** token-guarded
  POSTs. `POST /apply` (the **Apply** click) posts a `detectors: [{index, type,
  params}, ...]` list — one entry per detector the user tuned (the auto-seeded one
  plus any edited via the picker; `_parse_tuned_detectors`, with a fallback to the
  legacy single `detector` object) — into `apply_tuned_config` → responds with the
  updated/preserved detector types + **self-shuts-down** so the command reports what
  changed; an invalid config returns **400 and keeps serving**. `POST /labels` (the **Save incidents** click) validates
  via `parse_incident_labels` and writes a versioned file through
  `versioned_labels_path` into `incidents/<metric>/`, then **keeps serving** (labels
  save repeatedly while you tune; only Apply ends the session); invalid labels return
  **400 and keep serving**. `POST /autotune` (the **Run autotune** click, the
  **Autotune** mode) reloads the metric's datapoints from the `internal_manager`
  handle **constrained to the window the cockpit is showing** — the page posts its
  current `{start, end}` ms window (the **Points shown** trim), and `_autotune_window`
  maps it to the half-open `load_datapoints` bounds (upper bound nudged one interval
  past the last shown point) so the engine tunes on **exactly the series the user
  sees and scores**, not the full history (an absent/malformed window falls back to
  full history). It projects the POSTed labels YAML (the page's current ground truth)
  onto the grid, runs the shared `autotune/runner.autotune_from_data(...)` over the
  metric's `autotune:` config, and replies with the winning detector (shaped via
  `seed_detector_params`) + `consecutive_anomalies` + score + decision log for the
  page to **re-seed** every knob; it **keeps serving** (repeatable, advisory) and
  persists nothing — any error returns **400 and keeps serving**. It also **streams a
  structured run-log to the terminal** through `server.echo` (the command's
  `click.echo`): a cyan banner then the engine's `LABELS → SEASONALITY → DETECTOR
  SELECT → GRID SEARCH → WINDOW → RESULT` blocks — the **same** `StageLogRenderer`
  (`cli/_output.py`) the `dtk autotune` command uses, so the cockpit's terminal log
  matches `dtk run`'s load/detect/alert format. The engine (`run_autotune_engine`)
  quiets the windowed detectors' per-candidate "seasonality falls back to global"
  warning for the duration of a tune (the grid builds dozens of throwaway candidates;
  the under-fill of the *chosen* seasonality is still surfaced as a structured
  `window` advisory), so the log stays clean instead of flooding. `/autotune` needs
  the `metric_config` + `internal_manager` handles `build_tune_server` now carries
  (the tune command passes them); omit them (static preview) and it returns 400.
  `dtk tune --no-serve` writes a static read-only preview
  file (sliders recompute, no write-back; **Save incidents** downloads the labels
  file instead; **Autotune** is unavailable — no live server).

**On the hosted platform** (`dtk serve`, RFC 0001 4d) the same bundle is served at
`/tune/{project}/{metric}` (`serve/tune_web.py`). The payload gains three optional
fields the cockpit reads: `apply_mode` (`pr` relabels Apply to **Propose change** and
reads a `pull_request` in the answer), `preview_note` and `autotune_note` (shown in
place of the `dtk tune` hints when `save_url` / `autotune_url` are null). Error bodies
may be `{"error": …}` JSON (`errorText`). Run autotune on the platform answers with a
job (`{job_id, poll_url}`) instead of the result; `pollAutotune` follows `poll_url` until
the job ends and then takes the same `AutotuneResult` path. `dtk tune`'s payload sets
none of these, and its `/autotune` answers synchronously, so its page is unchanged.

Unlike `run`/`autotune`, `dtk tune` takes **no pipeline lock** — it neither runs
the pipeline nor persists detections, it only edits a config file (the **Autotune**
mode computes a config server-side but persists nothing — no run record,
`__tuned_<id>.yml` or detections — so the lock-free property holds; the user
**Apply**s the searched config like any other). Changing the
detector params changes the `detector_id`, so detections recompute under the new
id on the next `dtk run` (the live preview is the TS approximation; the next real
run is the source of truth).

### The website playground

The marketing site's interactive playground (`website/src/pages/playground.astro`)
is **not a separate demo** — it is a **literal instance of this cockpit renderer**
(`report/tune.ts`) fed a **synthetic** metric instead of a real `_dtk_datapoints`
series. This is the "the playground is a continuation of the real product"
contract, enforced structurally by shared imports rather than by convention: the
same chart, detector worker, four modes (Tune / Review / Label / Autotune), HUD,
mode-aware rail, live recall/FDR metrics and warm-up honesty the tool ships. The
only extra layer is a data-**generator** toolbar (rhythm / noise / trend / interval
/ incident / size) the real product doesn't need, plus a one-click autoreg
"shape-break showcase".

- `website/src/scripts/playground/payload.ts` — the one adapter: a synth `Series`
  (`demo/synth.ts`) → the exact `TunePayload` the cockpit consumes, with the three
  server hooks (`save_url` / `labels_save_url` / `autotune_url`) **nulled**. That is
  precisely the `dtk tune --no-serve` shape, so every backend action degrades to its
  offline form (Apply → a preview note, Save → a download, Autotune → a "needs the
  live server" note) with no code path of its own. It sits ABOVE `demo/` (like
  `report/`), so `demo/` stays the shared lower layer.
- `website/src/scripts/playground/main.ts` — the composition root: reads the
  generator toolbar, builds the payload, and (re)mounts the cockpit. Because the
  cockpit builds its state once at mount, a data change **re-mounts** `render()`
  (idempotent). Two **purely additive** extension points on `tune.ts` support this
  without changing product behavior (the shipped HTML calls `render(payload, mount)`
  with neither): an optional `hooks.onState` callback (so a regeneration carries the
  user's tuned knobs across the re-mount) and a returned `{ destroy, resize }` handle
  (`destroy` releases the worker + global listeners before each re-mount; `resize`
  repaints the canvas on a live theme toggle — the canvas reads brand tokens off
  `:root`, flipped per-theme by `landing.css`, so it re-themes for free).
- The detector Web Worker is bundled to a string and injected as `__DTK_WORKER_SRC__`
  by `astro.config.mjs` (`vite.define`) — the **same** define `gen-tune-bundle.mjs`
  uses for the shipped bundle — so `tune.ts` runs byte-for-byte unmodified on the
  site build.
- The cockpit's injected stylesheet carries **no palette** (v0.95.0, RFC 0004): it
  reads the page's tokens — `tokens.css` in the `dtk tune` shell (light/dark), the
  site's `brand.css` + `landing.css` on the playground. The playground still retints
  `.dtk-tune` under `[data-theme='dark']` in its own CSS. The theme toggle
  (`core/theme.ts`) mounts only on an app shell (`<html data-dtk-shell>`), so the
  playground keeps the site's own switch and the bundle never touches the site's
  `data-theme`. The landing's charts define no `--chart-*` tokens, so `token()`
  falls back to `--term-bg` / the old dark hexes there; the playground sets the
  light values of `tokens.css` under its light theme, so its chart follows the page
  like `dtk tune`'s. Below 520 px the cockpit's mode buttons share one row
  (`tune/style.ts`) and the playground's slim header keeps only the logo, the
  theme switch and Get started.

The "playground can't drift from the product" property is then made hard by the
`website` CI job (see the contributing rule): it runs the parity checks (the TS
port against the committed golden, tolerant 1e-6) + regenerates all committed
bundles and fails on any stale bundle (`git diff --exit-code`), converting what
were manual release-checklist steps into a code-enforced gate. (It does not
byte-diff `golden.json` — that regenerates locally via `gen-demo-golden.py`; the
parity check catches a golden that no longer matches the port.)

**Embedded in the metric page (v0.99.0, RFC 0004 phase 3).** `tune.ts` exports
`renderTune`; the ui bundle imports it (and `report.ts`'s `renderReport`), so
`gen-ui-bundle.mjs` builds `tune.worker.ts` first and injects `__DTK_WORKER_SRC__`.
`TuneHooks.embedded` hides the cockpit's own header (`dtk-tune-embedded`, a
viewport-height root) and `onApplied` fires after a successful local Apply so the page
re-reads the metric. On `dtk ui` the payload comes from `control/tune.py`
`tune_payload` (`GET /api/tune-payload/<m>`, `apply_mode = "local"`, save/labels/
autotune URLs under `/api/tune/<m>/…`); Apply = `control.tune.apply_tuned`
(`apply_tuned_config` + the handle's metric list refreshed, a `metric_tune_apply`
`ActionEvent`), labels = `save_labels`, autotune = `run_autotune` over the tune server's
`_run_autotune`. No `dtk tune` subprocess is spawned for the tab; the CLI is unchanged.

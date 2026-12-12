# Auto-tuning a Detector

`dtk autotune` automatically configures a metric's detector from its data — and,
if you can supply them, from labeled incidents. Instead of hand-picking a
detector type, threshold, window, seasonality and alert window, you point
autotune at a metric and it searches for the best configuration, then writes a
**new, annotated** metric YAML you can review and run.

It is a separate pipeline from `load → detect → alert`: it reads the metric's
already-loaded `_dtk_datapoints`, runs a cross-validated search, and emits
`metrics/<name>__tuned_<id>.yml`. **It never edits your original config and never
sends alerts.**

> **Fastest path:** let your AI agent drive the whole flow. With `dtk mcp`
> connected (see [Connect your AI agent](../getting-started/ai-agents.md)), ask it to
> find the best detector for a metric. It follows the `autotune` guide: runs the
> seasonality interview, writes the incidents file, runs `dtk autotune`, and explains
> the chosen config and how it behaves against your database.

## What It Searches

Autotune searches four (or five, when supervised) dimensions and cross-validates
every choice:

1. **Seasonality** — greedily builds the best `seasonality_components` grouping
   from the metric's available seasonality columns: the built-ins
   (`hour`, `day_of_week`, `day_of_month`, `month`, `is_weekend`) plus any
   columns your query declares. (`is_holiday` is skipped — the holiday calendar
   isn't implemented yet, so it is always `false` and carries no signal.)
2. **Detector type** — a distribution decision tree votes per seasonality group:
   Gaussian / light-tailed → `zscore`; heavy tails or outliers → `mad`; skewed →
   `iqr`; clean/normal-looking dynamics → a mildly conservative vote for
   `autoreg`. The vote only orders the candidates — all four types are still
   grid-searched, and cross-validation picks the winner.
3. **Hyperparameters** — a bounded coordinate grid search over `threshold`,
   recency weighting, detrending and `window_size` for the windowed types
   (`mad`/`zscore`/`iqr`); `autoreg` sweeps its own axis set — `threshold`,
   `lags`, stabilization and `window_size` — since it has no weighting,
   detrend or seasonality. Both maximize a cross-validated score.
4. **History window** — prefers a larger `window_size` on near-ties ("more
   history is better"), and sets `loading_start_time` to cover the lead-in (and
   pins the detector's `start_time` to it, so the first `dtk run` detects across
   all loaded history).
5. **Alert window** (supervised only) — sweeps `consecutive_anomalies` first,
   then a 2-D sweep of `anomaly_window` × `min_anomaly_share` OR-ed with that
   consecutive rule, against the labeled incidents; the fraction pair is
   adopted only on a strictly better score.

Cross-validation is automatic **walk-forward** (expanding-window) folds — there
are no split ratios to choose.

A tuned config is an ordinary detectkit config: one chosen detector reusing the
same windowed detectors and the same [`detector_id`
identity](detectors.md#detector-identity-and-recomputation) as everything else.

## Before You Tune: Load the Data

Autotune reads the metric's **already-loaded** datapoints from
`_dtk_datapoints`. If a metric has never run, load it first — and load enough
history, since more history tunes better:

```bash
# Load the metric (optionally backfill more history with --from)
dtk run --select api_error_rate --steps load --from "2026-01-01"
```

Then tune.

### Restricting the training window (optional)

By default autotune searches **all** loaded datapoints (capped at the most
recent 50,000 points unless you raise `autotune.max_history`). To tune against a
specific slice of history — without re-loading — pass `--from` / `--to` to the
`autotune` command itself (UTC, `YYYY-MM-DD` or `YYYY-MM-DD HH:MM:SS`):

```bash
# Tune only on spring 2026, even if years of history are loaded
dtk autotune --select api_error_rate --from "2026-03-01" --to "2026-06-01" \
  --incidents incidents/api_error_rate.yml
```

This is useful when an old regime no longer reflects current behavior and you
want the search to learn only from recent patterns.

## The Supervised Path (Recommended)

When you can tell autotune *which* points were real incidents, it optimizes
directly against them — picking the detector, threshold and alert window that
catch your incidents while keeping false positives down.

### 1. Write an incidents file

The incidents (labels) file is the contract. It is YAML or JSON; **all times are
UTC**, and each incident is either an **interval** (`{start, end}`) for a
sustained problem or a **point** (`{at}`) for a single spike:

```yaml
# incidents/api_error_rate.yml
metric: api_error_rate          # optional; must match the metric being tuned
timezone: UTC                   # optional; interprets the naive times below
incidents:
  - start: "2026-05-02 14:00:00"
    end:   "2026-05-02 16:30:00"
    label: payment-gateway outage   # optional, free text
  - at: "2026-05-11 09:05:00"        # a single anomalous point
    label: deploy spike
```

See [autotune-incidents-example.yml](../examples/autotune-incidents-example.yml)
for a fully commented file, and the [reference](../reference/autotune.md#labels-file-format)
for the complete schema.

`dtk init` scaffolds an `incidents/` directory beside `metrics/` with an example
labels file, so the layout above is ready to fill in.

> **Prefer to keep labels in the metric config?** Declare the same incidents
> inline under the metric's `autotune:` block instead of a separate file — handy
> for a metric with one or two known incidents:
>
> ```yaml
> autotune:
>   incidents:
>     - {start: "2026-05-02 14:00:00", end: "2026-05-02 16:30:00", label: outage}
>     - {at: "2026-05-11 09:05:00", label: deploy spike}
>   incidents_timezone: UTC   # optional; interprets the naive times above
> ```
>
> `incidents` and `labels_file` are mutually exclusive. The `--incidents` flag
> still overrides either.

> Can't enumerate the incidents from memory? Mark them visually in
> [`dtk tune`](tuning.md): run `dtk tune --select api_error_rate`, then switch to
> **Label** mode (drag spans, **Threshold capture** to grab every span past a
> line, **Lasso anomalies** to loop around a cloud of outliers) or **Review**
> mode (confirm fired alerts as incidents), and click **Save incidents**. That
> writes versioned files into `incidents/api_error_rate/` — the **same store
> autotune reads**. Autotune **auto-discovers** the newest labels there, so once
> you've labeled you just run `dtk autotune --select api_error_rate` with no
> `--incidents` flag needed (the flag still wins if you pass it explicitly).

### 2. Run it

```bash
dtk autotune --select api_error_rate --incidents incidents/api_error_rate.yml
```

Autotune searches, cross-validates against your incidents, and writes
`metrics/api_error_rate__tuned_<id>.yml`.

### What you'll see

The command streams its search as a stage tree — one block per dimension, then a
`RESULT` summary — so you can watch the decisions in real time:

```text
Found 1 metric(s) to tune
Tuning metric: api_error_rate
  Config file: metrics/api_error_rate.yml
  Training span: 26,208 points (interval 300s)
  Labels: file incidents/api_error_rate.yml
  ┌─ LABELS
  │   2 interval(s) + 1 point(s) → supervised mode (31 labeled grid point(s)); scoring=mcc
  ┌─ SEASONALITY
  │   chose hour, day_of_week (score 0.41 → 0.58)
  ┌─ DETECTOR SELECT
  │   votes — mad:2.0, zscore:1.0; shortlist: mad, zscore
  ┌─ GRID SEARCH
  │   mad: best score 0.78 (threshold=3.0, window_size=4320)
  │   zscore: best score 0.71 (threshold=3.5, window_size=4320)
  ┌─ WINDOW
  │   consecutive_anomalies=3 (max mcc=0.78 on labeled incidents)
  ┌─ RESULT
  │   Winner: mad(threshold=3.0, window_size=4320)  mcc=0.781
  │   Seasonality: ['hour', 'day_of_week']  |  CV folds: 0.74 0.79 0.77 0.81 0.80
  │   Wrote metrics/api_error_rate__tuned_3f9c1a2b.yml  (run_id=3f9c1a2b)
  │   Evaluated 9 candidate(s); persisted winner, pruned 0 superseded run(s)
  └─ Re-run with: dtk run --select api_error_rate__tuned_3f9c1a2b

Done. Tuned 1 metric(s), 1 succeeded.
```

Reading it top to bottom: the **LABELS** line confirms how many of your incidents
landed on loaded grid points (and whether the run is supervised); **SEASONALITY**
/ **DETECTOR SELECT** / **GRID SEARCH** / **WINDOW** show each chosen dimension
with its cross-validated score; **RESULT** names the winning detector, its
per-fold CV scores, and the file it wrote. An **unsupervised** run looks the same
minus the `WINDOW` block (no labeled incidents to sweep the alert window against).
Add `--dry-run` to print this whole tree **without** writing the config, the
detections, or the audit row — handy to preview what autotune would choose.

## The Unsupervised Fallback

If you pass no labels — no `--incidents`, no `labels_file` in the config — tuning
falls back to an **unsupervised** objective that rewards a low false-positive
rate and stable, clean separation across folds:

```bash
dtk autotune --select api_error_rate
```

This still picks a detector, hyperparameters, seasonality and window; it just
cannot optimize for *your* notion of an incident. Use it to get a sane starting
configuration, then refine with labels later.

> **In an interactive terminal**, before falling back, autotune first asks
> whether you want to enter the incidents now (`No incident labels provided.
> Enter them now?`) — answer **No** for the unsupervised path above, or type
> incident windows at the prompt for a quick supervised run without writing a
> file. In a **non-interactive** context (cron, CI, piped input) there is no
> prompt: it goes straight to unsupervised.
>
> Note also that supervised mode only engages if your labeled incidents actually
> land on **loaded** datapoints. If every labeled timestamp falls outside the
> loaded series (e.g. the history wasn't backfilled far enough), no grid point
> is marked and autotune silently runs unsupervised — load the incident window
> first (see below).

## Choosing the Scoring Metric

Autotune maximizes a single scoring metric across the walk-forward folds. The
default is **MCC** (Matthews correlation coefficient), which uses the whole
confusion matrix and is well-suited to rare anomalies. Override it with
`--scoring`:

```bash
# Favor catching every incident (recall) over avoiding false pages
dtk autotune --select api_error_rate \
  --incidents incidents/api_error_rate.yml \
  --scoring f_beta
```

| Scoring metric | Use when |
|---|---|
| `mcc` (default) | Balanced, robust to rare anomalies — a safe default |
| `f1` | You weight precision and recall equally |
| `f_beta` | You want to tilt toward recall (a miss is worse than a false page) or precision |
| `balanced_accuracy` | Class balance matters and you want both rates weighted equally |
| `roc_auc` | You care about ranking/separability across thresholds |
| `pr_auc` | Heavily imbalanced data — emphasizes the positive (anomaly) class |
| `event_f1` | Your labels mark whole incident *windows* and you want scoring to match the alert pipeline's own recall/false-alert-rate (the `dtk tune` cockpit's metrics bar) instead of per-point coverage |

See the [scoring-metrics catalog](../reference/autotune.md#scoring-metrics) for
one-line definitions of each. The recall-vs-precision trade-off is the usual
knob: optimize for recall (`f_beta` tilted toward recall) when missing an
incident is the expensive outcome; optimize for precision when false pages are.
`event_f1` is a different axis entirely — segment-aware vs pointwise scoring —
see the reference for the counting rules and when to prefer it.

## Reading the Annotated Config + CV Score

The emitted YAML leads with a `#` comment block that walks **every** decision
before the real config begins:

- the **training period** and the labels used,
- the **seasonality** rationale (why those `seasonality_components`),
- the **detector votes** (which distribution the data looked like, per group),
- the **grid-search winner** with its **CV score** and **per-fold scores**,
- and the **window choice**.

Read this header to understand *why* the configuration looks the way it does
before trusting it. Below the header is an ordinary metric config — a single
chosen detector with the chosen seasonality, and your query/alerting carried
over.

Each run is also recorded as one row in the `_dtk_autotune_runs` audit table
(see [Inspecting the search](#see-how-it-behaves) and the
[reference](../reference/autotune.md#_dtk_autotune_runs-table)).

## Applying the Tuned Config

The tuned config is a normal metric YAML — run it like any other:

```bash
dtk run --select api_error_rate__tuned_<id>          # load → detect → alert
dtk test-alert api_error_rate__tuned_<id>            # if alerting is configured
```

**If you hand-edit the detector** below the comment header, you change its
parameters — and a detector's identity is a hash of its parameters, so the old
detections orphan under the previous `detector_id`. Recompute under the new id
and prune the orphans:

```bash
# Recompute detections under the edited detector
dtk run --select api_error_rate__tuned_<id> --steps detect --full-refresh

# Prune the now-orphaned detections from the old detector_id
dtk clean --select api_error_rate__tuned_<id> --execute
```

See [Detector Identity and
Recomputation](detectors.md#detector-identity-and-recomputation) for why this is
needed.

## Which Engine Runs: `engine: auto`

There are two engines, and by default (`engine: auto`, since v0.93.0) detectkit picks
one per run:

| The run has… | `auto` runs | Why |
|---|---|---|
| no labeled incidents (most metrics) | `profile` | built for the no-label case (below) |
| labeled incidents (`incidents/<metric>/` or `--incidents`) | `search` | it scores every candidate against the labels |
| an `autotune.detector_types` restriction | `search` | only the search honors that list |

The run log and the tuned config's header say which engine ran and why
(`ENGINE: engine auto → profile: no labels`). Pin one with `--engine search|profile` or
`autotune: {engine: …}`. Until v0.93.0 the default was `search`; a metric that set
`engine:` explicitly is unaffected.

## The `profile` Engine: Built for Metrics Without Labels

Most monitored metrics have no incident labels. The `search` engine falls back to a
heuristic objective on them, and it measured badly there. On product-shaped series
it caught 8 % of incidents and dropped the seasonal keys that matter: its window is
capped by the cross-validation budget, below what any seasonal group needs (see
`benchmarks/README.md`, "Autotune audit"). On real production series with no labels
it dropped the keys on every metric and settled on 6σ thresholds that raised no
alert in 3.5 held-out weeks. The `profile` engine (RFC 0003) is built from the
no-label case instead, and `auto` runs it whenever there are no labels:

```bash
dtk autotune --select orders                    # auto → profile without labels
dtk autotune --select orders --engine profile   # pinned
```

Or set it once in the metric:

```yaml
autotune:
  engine: profile              # or auto (the default) / search
  alert_budget_per_week: 0.5   # excess alerts/week the threshold may add (default 0.5)
```

It runs four deterministic steps and prints each in the run log
(`PROFILE → SEASONAL KEYS → RECIPE → CALIBRATION → BACKTEST`):

1. **Profile.** The value type picks a transform: `sqrt` for small counts, `log`
   for non-negative values.
2. **Seasonal keys, label-free.** Every seasonality column in the loaded data
   (built-in `seasonality_columns` or query keys) is a candidate. A key is kept
   only when knowing it predicts held-out values better: at least 5 % overall and
   in both halves of the held-out stretch. A key that splits the series exactly
   like another (UTC hour vs local hour) is skipped. Keys combine as additive
   components or as one conjunction.
3. **Recipe.**
   - Metrics with keys get `mad` in
     [`seasonality_mode: baseline`](../reference/detectors/shared-parameters.md#seasonality-mode-baseline):
     a one-week level, the profile over a lookback sized for about 8 samples per
     key combination (2–8 weeks), the transform, and clamp.
   - Metrics with no keys get `autoreg`.
   - Every recipe carries the alert rule `consecutive_anomalies: 3` OR "at least
     50 % of the last ~4 hours anomalous".
4. **Calibration.** The detector is replayed over the history at thresholds 3,
   3.5, 4, 5 and 6, and alerts are counted with that rule and the metric's
   alerting `direction`. An alert that survives even the highest threshold is a
   strong deviation, likely real, so only the **excess** counts: the alerts a
   lower threshold adds on top of those. The engine picks the lowest threshold
   whose excess is within `alert_budget_per_week`. With labels, it picks the best
   alert-level event F1 among those thresholds. Labels never choose the model.

The **backtest** line (alerts a week, share of time in alert, longest quiet
stretch) is what the chosen config would have done over the history.

On the audit's product-shaped series the engine reached 0.91 F1 at 0.02 false
alerts a week. It chose the right seasonal keys on 26 of 30 series, where
`search` chose them on 4. It runs in under a second per metric. The output is
the same annotated `__tuned_<id>.yml`.

The [`dtk tune`](tuning.md) cockpit draws a baseline-mode band too. Its
Autotune mode re-seeds the knobs (Seasonality mode, Profile lookback, Transform)
from a `profile` winner like any other.

## The `autotune:` Block (for Experts)

You can pin or constrain the search by adding an `autotune:` block to a metric
YAML. It is fully optional — absent means "tune everything automatically":

```yaml
autotune:
  enabled: true
  detector_types: [mad, zscore]      # restrict candidates (subset of mad/zscore/iqr/autoreg)
  scoring_metric: mcc                # default optimization target
  beta: 1.0                          # only used for scoring_metric: f_beta
  labels_file: incidents/orders.yml  # external labels file, OR inline (below)
  # incidents:                       # inline labels — mutually exclusive with labels_file
  #   - {start: "2026-05-02 14:00:00", end: "2026-05-02 16:30:00", label: outage}
  #   - {at: "2026-05-11 09:05:00", label: deploy spike}
  # incidents_timezone: UTC          # interprets the naive times above (default UTC)
  seasonality_candidates: [hour, day_of_week]
  fixed_params: {window_size: 4320}  # pin hyperparameters (excluded from the search)
  folds: 5                           # number of walk-forward folds
  max_history: 50000                 # cap training points
  engine: auto                       # auto (default) | search | profile — see above
  alert_budget_per_week: 0.5         # profile engine: excess alerts/week the threshold may add
```

Command-line flags win: `--engine` overrides `engine`, and `--scoring` and `--incidents` override the block's
`scoring_metric` / `labels_file` / `incidents`. See
[autotuned-metric-example.yml](../examples/autotuned-metric-example.yml) for a
worked block, and the [reference](../reference/autotune.md#autotune-config-block)
for every field.

## See How It Behaves

The quickest view is an **HTML report** — add `--report` to the tune:

```bash
dtk autotune --select api_error_rate --incidents incidents/api_error_rate.yml --report
```

It writes a self-contained `reports/<name>__tuned_<id>.html` charting the winning
detector's values, confidence band, flagged anomalies and the alerts it would
fire, with a period selector — no BI or SQL setup, nothing leaves your browser.
See [Visualizing results](visualizing-results.md) for the full picture (and
`dtk run --select <m> --report` for the live config).

To query the raw rows instead, join recent datapoints with its detections —
`value` vs `confidence_lower` / `confidence_upper` vs `is_anomaly` vs `severity`
— for the run's **winning `detector_id`**. Get that id from the latest
`_dtk_autotune_runs` row:

```sql
SELECT run_id, created_at, mode, scoring_metric, score,
       chosen_detector_type, winning_detector_id
FROM <internal>._dtk_autotune_runs           -- add FINAL on ClickHouse
WHERE metric_name = 'api_error_rate'
ORDER BY created_at DESC
LIMIT 5
```

Then chart the winning detector. The query is the same shape on every backend;
only JSON extraction and dedup differ:

**ClickHouse**

```sql
SELECT timestamp, value, confidence_lower, confidence_upper, is_anomaly,
       JSONExtractFloat(detection_metadata, 'severity') AS severity
FROM <internal>._dtk_detections FINAL
WHERE metric_name = 'api_error_rate'
  AND detector_id = '<winning_detector_id>'
  AND timestamp >= now() - INTERVAL 7 DAY
ORDER BY timestamp
```

**PostgreSQL**

```sql
SELECT timestamp, value, confidence_lower, confidence_upper, is_anomaly,
       (detection_metadata::jsonb ->> 'severity')::float AS severity
FROM <internal>._dtk_detections
WHERE metric_name = 'api_error_rate'
  AND detector_id = '<winning_detector_id>'
  AND timestamp >= now() - INTERVAL '7 days'
ORDER BY timestamp
```

**MySQL (8.0+)**

```sql
SELECT timestamp, value, confidence_lower, confidence_upper, is_anomaly,
       JSON_EXTRACT(detection_metadata, '$.severity') AS severity
FROM <internal>._dtk_detections
WHERE metric_name = 'api_error_rate'
  AND detector_id = '<winning_detector_id>'
  AND timestamp >= NOW() - INTERVAL 7 DAY
ORDER BY timestamp;
```

For full charting recipes (the value with its confidence band, anomaly markers,
severity breakdowns) point any BI tool at these tables — see
[Visualizing Results](visualizing-results.md).

## See Also

- [`dtk autotune` reference](../reference/autotune.md) — every flag, the labels
  schema, the `autotune:` block, the scoring catalog, and the
  `_dtk_autotune_runs` columns
- [Detectors Guide](detectors.md) — what each detector computes and the shared
  parameters autotune searches over
- [Visualizing Results](visualizing-results.md) — chart the tuned detector in any
  BI tool
- [Project UI](project-ui.md) — a project-wide view whose pipeline panel can
  also drive `dtk autotune` from the browser
- [CLI Reference](../reference/cli.md) — the rest of the `dtk` commands
- [autotune-incidents-example.yml](../examples/autotune-incidents-example.yml) —
  a commented labels file
- [autotuned-metric-example.yml](../examples/autotuned-metric-example.yml) — a
  metric with an `autotune:` block

---
paths:
  - "detectkit/detectors/**"
  - "detectkit/autotune/**"
  - "detectkit/orchestration/task_manager/_detect_step.py"
  - "detectkit/cli/commands/autotune.py"
  - "benchmarks/**"
  - "tests/unit/test_autotune*"
  - "tests/unit/test_autoreg*"
  - "tests/unit/test_windowed*"
  - "tests/unit/test_statistical*"
  - "tests/unit/test_manual_bounds*"
  - "tests/unit/test_seasonality*"
  - "website/scripts/gen-demo-golden.py"
  - "docs/guides/detectors.md"
  - "docs/guides/autotuning.md"
  - "docs/reference/autotune.md"
  - "docs/reference/detectors/**"
  - "docs/rfcs/0003-*.md"
---

# Architecture — detection and auto-tuning

> Part of the contributor context, split out of the always-loaded core [architecture.md](../architecture.md). Claude Code loads this file when a session touches a matching path (`paths:` above). Facts about this area land **here**, never in the core. Keep it under 40 000 characters (`wc -m`).

## Detection

`detectkit/detectors/base.py` defines `BaseDetector`. Each detector implements
`_validate_params()` (fail fast at construction), `detect(data) ->
list[DetectionResult]`, and `_get_non_default_params()`. `data` is the dict from
the loader (`timestamp`, `value`, `seasonality_data`, `seasonality_columns`),
including the historical context window. Shared preprocessing helpers
(`_preprocess_input` for `input_type`, `_apply_smoothing` for EMA/SMA) live here.

`get_context_size()` reports how many historical points the detect step must load
before the first scored point (window size + smoothing warm-up + 1 for
change-based `input_type`).

**Detector identity.** `get_detector_id()` = first 16 hex chars of
`sha256(class_name + version_tag + sorted(non_default_params))`. **Every
parameter that changes detection output is hashed** — `threshold`,
`window_size`, `seasonality_components`, `smoothing`, weighting, `detrend`, etc.
Changing any of them yields a new `detector_id`, so detections recompute under
the new id instead of silently mixing two regimes in `_dtk_detections`.
`ALGORITHM_VERSION` feeds the hash too, so an algorithm change forces
recomputation for the same params (the windowed detectors are at v2).

**Windowed statistical detectors.** `detectkit/detectors/statistical/_windowed.py`
(`WindowedStatDetector`) is a template-method base owning the entire per-point
pipeline: preprocessing → trailing window (current point excluded) with NaN
filtering → optional **time-aware recency weighting** → optional **robust linear
detrending** (split-median slope) → global statistics + per-seasonality-group
multipliers → confidence interval, anomaly flag, severity/direction metadata.
Opt-in **`stabilization: clamp`** changes what later windows *see*, not what gets
scored: once a point is flagged anomalous, it is winsorized to the confidence
bound it violated before entering any later trailing window (global or
seasonality-group), so a sustained incident can't inflate the spread and drag
the band wide enough to mask its own tail; `get_context_size()` adds one extra
`window_size` of warm-up when it's enabled, so an incremental batch reproduces
the same substitution history a continuous run would see.
A seasonality group's multiplier engages only when the trailing window holds
`min_samples_per_group` points of the current point's key; since same-key points
recur once per *cardinality*, the window must span ≈ `min_samples_per_group ×
distinct_keys` (hourly `hour` ⇒ ≈ 240) or **every** point falls back to the global
band — a silent no-op at the default `window_size = 100`. `detect()` logs a
one-time warning (`_warn_if_groups_cannot_fill`) when the window is too small to
ever fill a group.
Subclasses add only class-level defaults plus three hooks — `_compute_stats`,
`_build_interval`, `_severity`:

- `mad.py` (`MADDetector`) — median + MAD; MAD scaled by **1.4826** so
  `threshold` is in σ-equivalents comparable with z-score (default 3.0).
- `zscore.py` (`ZScoreDetector`) — mean + std.
- `iqr.py` (`IQRDetector`) — q1/q3 + IQR.

**`seasonality_mode: baseline`** (opt-in; `_baseline.py`, a mixin on the template)
is the second way the template uses `seasonality_components` (RFC 0003):
- each point is reduced, when it is processed, to a fixed residual: z minus the
  level (the median of the `window_size` stabilized points before it) minus each
  component's additive offset;
- an offset is the median residual (before that component) of past points with
  the same key combination within `seasonality_lookback` points;
- the subclass hooks compute the interval over the window of residuals, centered
  on level plus offsets.

`window_size` and `seasonality_lookback` therefore do separate jobs. Under
`multiplier` one window had to be short for a fresh level and long for the
groups to fill, and separate groups compounded ratios against a variance the
rhythm had already inflated. That is the root of Case C-002.

`get_context_size` adds `max(window_size, lookback)`, twice that with clamp, and
residuals are never rewritten, so incremental batches match a continuous run
exactly. `transform` (`log` / `sqrt`, `_baseline.apply_transform`) runs after
preprocessing in both modes; bounds are inverted back to the original units, and
values outside the domain are not scored (`outside_transform`).

The tune cockpit tunes them. The parity-checked TS port (`demo/detector.ts`,
`runBaseline`) mirrors `_baseline.py`, including `warmupRequirement` ==
`get_context_size`, and is covered by golden cases. The cockpit gains Seasonality
mode / Profile lookback / Transform knobs; its under-fill warning reads the lookback
in baseline mode, and Apply writes the three params.

Keep the windowed detectors detector-agnostic: a new statistical detector should
implement only the three hooks + defaults, never duplicate the pipeline.

**Batched detection (v0.94.0).** `detect()` runs a batched path whenever the
detector implements `_compute_stats_rows` (the three built-ins do). It returns
**exactly** what the per-point loop returns: same flags, bounds and metadata, key
order included, compared with `repr` in `test_detect_batched_parity.py`. The
loop stays as the reference and the fallback. It runs for a subclass whose
`_compute_stats` is newer than its batched twin, for ±inf values or NaN
seasonality keys, and when `DTK_DETECT_LOOP=1` is set.
- `_windowed_fast.py` (multiplier mode) front-pads the series with
  `window_size` NaNs, so every row's trailing window is one row of a
  `sliding_window_view`. Seasonality groups are integer key codes compared with
  `==`, the same set `create_seasonality_mask` selects. `_baseline_fast.py`
  computes a block in dependency order: levels, then each component's offsets
  and residuals (block rows included), then the residual-window statistics.
- `_rowstats.py` holds the exact row-wise twins of `utils/stats.py`. Rows are
  grouped by member count, so each group compacts to a contiguous `(k, n)`
  array whose row-wise stable `argsort`, `cumsum` and pairwise `sum` repeat the
  1-D float operations. `np.interp` is emulated with its own C formula. Uniform
  weights use `np.partition` (rows holding `-0.0` take the 1-D helper, because
  a partition doesn't order signed zeros). Scalar `x ** 2` (C `pow`) can differ
  from an array square in the last bit, so the effective sample size squares
  per row. A reduction over a stride-0 broadcast may reorder its additions, so
  shared weights are normalized once as 1-D.
- `stabilization: clamp` is sequential. A block is speculative: it is accepted
  up to and including its first flagged row, and that row's clamp is written
  back. Flags come in runs, so after a clamp the points are scored one at a time
  by the loop's own step (`_score_point` in `_windowed.py`, `_baseline_point` in
  `_baseline.py`, on `PointContext` / `BaselineContext` views of the padded
  arrays) until `_CLAMP_CLEAN_RUN` (16) in a row pass unflagged; then blocks
  resume from 8 rows and double (v0.101.0). Before that, every flag restarted a
  4-row block, and a metric flagging half its points ran 2–3× slower than the
  loop (measured on autotune candidates: 4.6 s → 1.4 s).
- **`autoreg` (v0.101.0, `_autoreg_fast.py`).** A row is batched when its whole
  fit span `work[i - window_size - lags : i]` is finite; its design matrices
  then stack into `(k, window_size, lags + 1)` (filled column by column, so each
  slice is C-contiguous like the loop's `column_stack`). Exactness comes from
  repeating the loop's calls per slice: row-wise `mean`/`std`/`sum` over
  contiguous rows, a stacked `matmul` (same layout per slice, so the same BLAS
  path), the trace summed over a contiguous copy of the diagonal, a stacked
  `solve`, and the prediction as the same 1-D dot per row. A singular block
  goes through the loop's step (`lstsq` fallback); any other row (gaps, the
  series start, a NaN value) does too. Blocks hold ~2¹⁸ design elements: larger
  ones fall out of cache and get slower. Under clamp it steps after a flag and
  resumes at once (`_CLAMP_CLEAN_RUN` = 1: AR blocks restart cheaply). Without
  stabilization it skips the `score_from` context like the windowed detectors.
  The loop is `_score_point` + the shared `_emit_scored` (band, clamp, metadata).
- **`score_from`.** The detect step sets `data["score_from"]` to the first
  point it keeps. Without stabilization the windowed detectors skip scoring
  the context before it; baseline mode still records those rows' residuals.
  The scored points never change, and other detectors ignore the key. A
  scheduled run of a month-long window went from about 1.2 s of context
  scoring per metric to about 0.01 s.

`detectkit/detectors/statistical/manual_bounds.py` (`ManualBoundsDetector`) is
**separate and stateless** — no window, no statistics, just user `lower_bound` /
`upper_bound` checks (with optional `input_type`). It extends `BaseDetector`
directly.

`detectkit/detectors/statistical/autoreg.py` (`AutoregDetector`, type
`autoreg`) is detectkit's first **prediction-based** detector: per point it
fits AR(`lags`) on a trailing `window_size` window (numpy-only normal
equations with a tiny ridge + `lstsq` fallback), predicts ŷ from the previous
`lags` values and flags `|y − ŷ| > threshold·σ_r`, emitting the natural band
`ŷ ± threshold·σ_r` — it catches *dynamics/shape* anomalies (a value normal in
absolute terms but wrong given the last few points) that the level-modeling
windowed detectors can't. It is a **deliberate, documented exception** to the
"reuse the windowed template" rule — its own `BaseDetector` subclass, because
the template's NaN-gap window splicing would fabricate lag pairs and
seasonality multipliers are meaningless for a lag model. `stabilization:
"clamp"` is **default-on** (flagged points enter later fits clamped to the
violated bound — clamping, not ŷ-substitution, for the same band-collapse
reason as the windowed clamp); v1 has no seasonality/smoothing/weighting and a
strict NaN policy (a gap in the lag view → no score, never imputed; fit rows
with gaps are dropped, `min_samples` valid rows required).
`get_context_size() = window_size + lags` (+1 for change-based input, +
another `window_size` with stabilization). **Numerics (ALGORITHM_VERSION 2,
measured on NAB):** each fit window is centered/scaled before the normal
equations (an intercept column of ones next to raw ~1e9-scale lag columns
puts the Gram matrix's conditioning beyond float64 — garbage fits that the
clamp then amplified to inf), and the clamp substitution is capped to the
observed window range so a degenerate fit can never write an astronomic value
into later history; detection flags are affine-invariant. Fully **autotunable**
(via its `AxisSpec` — threshold/lags/stabilization/window axes only, see
Auto-tuning below) and **tunable in the `dtk tune` cockpit** (a `runAutoreg`
branch in the parity-checked TS port + a Lags knob; the windowed-only knobs
hide). The cockpit also exposes a **Min samples** knob (fit-rows floor, shown
for autoreg + the windowed detectors, hidden for `manual_bounds`), because an
autotune winner sized for a large window can carry a `min_samples` so high that
a smaller window/view can't collect it (the band then never appears, and there
was previously no way to lower it); the knob is **capped at the window size**
(its max tracks the Window slider) and the TS port clamps the effective
`min_samples` into `[lags + 2, window_size]` — mirroring the Python constructor's
validation and the config the cockpit emits, so the live band matches what Apply
would write instead of wedging to blank when `min_samples > window`.

`detectkit/detectors/factory.py` (`DetectorFactory`) is the registry mapping
type names to classes: `mad`, `zscore`, `iqr`, `manual_bounds`, `autoreg`,
and the alias `manual`.

## Auto-tuning (`dtk autotune`)

`detectkit/autotune/` is a **separate offline pipeline** from load/detect/alert,
invoked by `dtk autotune --select <metric>` (`cli/commands/autotune.py`). Given a
metric's already-loaded `_dtk_datapoints` (and optional labeled incidents), it
chooses the best detector configuration and emits an annotated tuned config; it
never edits the original metric and never alerts. Labeled incidents come from
`dtk tune` (its **Label** mode writes versioned `incidents/<metric>/` files);
`dtk autotune` **auto-discovers** the newest labels in that directory, so after
labeling you just run `dtk autotune --select <metric>` (no `--incidents` flag
needed).

The engine is **pure and DB-free** — it operates on the in-memory `data` dict and
reuses `WindowedStatDetector`/`DetectorFactory`/`detector_id` unchanged. The
command loads data, threads it into `run_autotune_engine(...)`, then persists the
run, emits the config, persists the winner's detections, and prunes superseded
prior winners. The plumbing from a metric's `AutoTuneConfig` + labels to the engine
(cap history → resolve scoring → project ground truth → build `TuneSettings` → run)
is factored into `autotune/runner.py` (`autotune_from_data`), shared verbatim by the
CLI command and the `dtk tune` server's **Autotune** mode (so autotuning in the
cockpit and on the command line are the same computation). Stages
(`AutoTuner.tune()`), each appending to a decision log:

1. **Seasonality search** (`seasonality_search.py`) — greedy over the metric's
   seasonality columns (single-add or merge-into-last to form conjunctive
   groups), rejecting groupings that would under-fill a group. The criterion is
   **decoupled from the flag-objective** (which is structurally biased *against*
   seasonality): a leak-free, walk-forward, **band-width-aware** Gaussian-NLL
   probe (`scoring.oof_residual_reduction`) scores how much conditioning on a
   seasonal key tightens the per-group center/scale the detector actually applies
   — measured on *held-out* folds, so over-fragmented groups fall back to global
   and can't win mechanically; the no-seasonality baseline scores 0, a move is
   accepted only on a margin **and** improvement in the majority of folds.
   `autotune.force_seasonality` pins the grouping and skips the search.
2. **Detector selection** (`detector_select.py`) — a distribution suitability
   spec **keyed by detector type name** (kept here, NOT on the detector classes,
   so detectors stay untouched and the feature is easy to remove). The vote is
   **advisory only**: it *orders* the types (most promising first); the grid
   search then evaluates **all** of them and lets cross-validation pick the
   winner, so a hand-tuned heuristic never excludes a detector.
3. **Grid search** (`grid_search.py`) — bounded coordinate sweep (threshold →
   recency weighting → **half-life** of that weighting when exponential is adopted
   (`half_life_grid`, fractions of the window floored at `min_samples/2`) → detrend,
   gated by a trend test → **stabilization** (`none`/`clamp`, adopted only on the
   same score-margin rule as `window_weights`/detrend) → window size → a **final
   threshold re-sweep** at the
   chosen window, since the optimal threshold depends on window size) maximizing
   the cross-validated score. The threshold grid carries high "near-suppress" rungs
   so a heavy-tailed metric can widen the band under the flag-rate budget instead
   of being trapped flagging its tail. Which axes apply is dispatched per
   detector type through the **`AxisSpec`** seam (`axis_spec.py`): the windowed
   types get exactly the axes above (behavior-identical), `autoreg` sweeps only
   threshold / **lags** (`TuneSettings.lags_grid`, min_samples floored at
   `lags + 2`) / stabilization / window and never receives
   `seasonality_components` (v1 rejects them); unlisted future types default to
   the windowed axes. The spec also drives the CV plan's context reservation
   (`max_context_size` — stabilization warm-up + lags, not just the raw max
   window, so folds never silently score unscorable points).
4. **Window selection** (`window_select.py`) — window grid in natural seasonal
   units, **plus a seasonality-fill candidate** (`seasonal_fill_window` =
   `min_samples_per_group × max_seasonal_cardinality`, capped to the fold budget)
   so CV can evaluate a window where a chosen grouping actually engages instead of
   silently falling back to global; if even the largest fold-feasible window can't
   fill the groups, `grid_search` logs a `window` advisory. The tie-break is
   **trend-gated** by `trend_present` (a midpoint-median
   test): stationary → prefer the **larger** window ("more history is better");
   trend / regime shift present → prefer the **smaller** (fresher baseline).
   Supervised runs also sweep the alert rule (`autotuner._select_alert_window`):
   the 1-D `consecutive_anomalies` loop first, then a 2-D (window × share)
   sweep of the **fraction rule OR-ed with the chosen consecutive rule** —
   scoring exactly the composite the pipeline deploys — adopted only on a
   strictly greater score (legacy rule wins ties, existing tunes byte-stable);
   an adopted pair emits `anomaly_window` as an exact-seconds duration
   (lossless grid-points round-trip) + `min_anomaly_share`.
   Because `trend_present` only compares the two halves' medians against the
   *global* MAD, it misses a level shift that sits off-center (both halves
   straddle it) or one big enough to inflate that MAD; `detect_level_shift`
   (`window_select.py`) backstops it — a NaN-aware scan of every split point
   against the *within-segment* scale, returning the **boundary index** — and when
   the series reads stationary yet a large (≥3σ within-regime) shift is present,
   the grid step logs a `regime` advisory (rendered as `REGIME` in the config
   header) naming a **concrete `--from <date>`** mapped from that index (recorded
   as `shift_at`). Advisory only: it changes no chosen parameters.
5. **Cross-validation + scoring** (`crossval.py`, `scoring.py`) — walk-forward
   expanding-window folds; because the windowed detector is causal, `detect()`
   runs **once** per candidate and each fold is scored by slicing the results (no
   leakage, no per-fold recompute). The fold scores aggregate as
   `mean − stability_lambda · downside_deviation` (`_aggregate`): a **downside-only**
   penalty (shortfalls below the mean, averaged over all folds — always ≤ the old
   `std`), so a regime-adaptive config that scores *better* on recent folds isn't
   punished for that upside spread. `stability_lambda` (default 0.5) is exposed via
   the `autotune:` block. Supervised metrics are pure numpy (MCC default, plus
   `f_beta`/`balanced_accuracy`/`roc_auc`/`pr_auc`/`event_f1`). `event_f1`
   (`scoring.event_f_beta`) is **segment-aware / point-adjusted**: contiguous
   True runs in `y_true` are incidents (RLE via `true_segments`) — ≥1 flagged
   point inside → 1 TP, none → 1 FN, flags outside any incident → pointwise
   FPs — aligning the engine's objective with the alert pipeline and the
   `dtk tune` cockpit's streak-span-overlap recall/FDR. Its fold slices stay
   **unmasked** (boolean-masking invalid points would splice distinct
   incidents together); segments the detector couldn't score anywhere are
   dropped from the truth (`scorable_event_truth`) rather than counted missed,
   and segments recompute fold-locally by slicing. The supervised alert-window
   sweep honors it too. With no labels
   the objective is `unsupervised_objective` = `0.4·budget + 0.3·sharpness +
   0.3·separation`: a smooth flag-rate **budget** (no flat cliff, one-sided so a
   clean metric isn't pushed to flag), **sharpness** (median band-relative
   distance of the *normal* points — directly rewards a **tight** interval, the
   term the old ratio-only objective lacked), and **separation** (flagged points
   clearly outside vs normal). All-suppress now scores only `w_budget`, so a tight
   band that isolates real extremes strictly beats doing nothing. No scipy/sklearn.

**The `profile` engine (RFC 0003 phase 2)** is a second engine behind the same seam.
`run_autotune_engine` dispatches on `TuneSettings.engine`, which comes from
`autotune.engine` / `--engine`. The default is **`auto`** (phase 4, v0.93.0):
`autotuner.resolve_engine` picks `profile` without labels and `search` with labeled
incidents or an `allowed_detector_types` restriction (only the search honors it); an
explicit engine passes through. An auto choice leads the decision log as an `engine`
entry (`ENGINE` in both config headers; the CLI echoes it). The level-shift `regime`
advisory is shared (`window_select.regime_advisory`): the search logs it when the
trend test reads stationary, the profile engine always checks. It lives in
`profile_engine.py`,
with `key_select.py` and `alert_sim.py` beside it, and it is built for metrics
**without labels**:
- **Profile.** The value type picks a transform.
- **Label-free key selection** (`key_select.select_keys`). The data becomes a
  causal one-week level plus a deviation. The greedy add-or-merge component moves
  are scored by the robust residual scale left on the held-out half. A move needs
  ≥ 5 % gain overall, gain in both quarters and ≥ 1 % of the no-key scale. Keys
  that partition like an already-usable key are skipped.
- **Recipe.** Metrics with keys get `mad` in `seasonality_mode: baseline`, with a
  one-week level, a lookback sized for about 8 samples per combination (2–8
  weeks) and clamp. Metrics with none get `autoreg`. Both carry `consecutive 3` OR
  a 4-hour 50 % fraction rule.
- **Calibration.** The threshold grid (3–6) is replayed through `alert_sim` with
  the alerting direction (`settings.alert_direction`). The budget
  (`alert_budget_per_week`, default 0.5) caps the **excess** alerts over the
  highest threshold's, because a deviation that survives 6σ is likely real, not
  noise to tune away. Labels choose only among thresholds within the budget.

It returns the same `AutoTuneResult` (`engine="profile"`, empty `cv_per_fold`,
`score` = alerts/week, or event F1 when supervised), so the emitter, persistence,
`dtk tune` (whose port draws the baseline band) and the hosted `run_autotune` work
unchanged.

`config_emitter.py` builds `metrics/<name>__tuned_<id>.yml` (deterministic
`run_id`) with a `#`-comment header rendering the decision log, validated through
`MetricConfig` before write. An optional `MetricConfig.autotune` block
(`config/metric_config.py`) constrains the search; resolved into `TuneSettings`
by the command. `dtk autotune` takes the same pipeline lock as `dtk run` (so the
two are mutually exclusive and `dtk unlock` clears a stuck autotune lock).

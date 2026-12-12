# detectkit benchmark harness

Quantitative detection-quality evidence for detectkit's detectors on labeled
public anomaly-detection benchmarks. This is **dev tooling** — a top-level
directory outside the `detectkit` package, excluded from the built wheel
(`[tool.setuptools.packages.find]` only includes `detectkit*`). It never ships
to users and has no bearing on the library's runtime behavior.

It exists to answer, with numbers instead of intuition:

- How do `mad` / `zscore` / `iqr` actually compare on real labeled anomalies,
  not just synthetic unit-test fixtures?
- Does `stabilization: clamp` help or hurt on sustained real-world incidents?
- Is the `autoreg` detector (shipped in v0.52.0) actually better than the windowed
  statistical family on any of these benchmarks?
- Is a from-scratch **Spectral Residual** implementation (see
  `spectral_residual.py`) good enough to be worth shipping as a library
  detector — measured here *before* that decision is made?

## Quickstart (offline, no downloads)

```bash
pip install -e .   # from the repo root, if imports fail
python -m benchmarks.run --datasets synthetic
```

This runs in seconds against a deterministic, offline synthetic series set
(see "Datasets" below) and prints/writes a markdown summary table plus a full
JSON dump of every per-series score.

```bash
# Quick smoke test with fewer series
python -m benchmarks.run --datasets synthetic --max-series 6

# Restrict to a subset of detectors
python -m benchmarks.run --datasets synthetic --detectors mad,iqr,spectral_residual
```

## Datasets

### synthetic (offline, default)

`datasets.load_synthetic()` generates ~2000-point series, deterministically
(`np.random.default_rng(seed)`, default seed `7`), cycling through four
families:

- **spikes** — level + Gaussian noise with a handful of injected point spikes.
- **seasonal** — a daily sinusoid with a few sustained anomalous windows that
  break the seasonal pattern.
- **ar2** — AR(2) autoregressive dynamics with one segment whose coefficients
  change (a genuine dynamics break, not just a level/variance shift) —
  exercises the kind of series an `autoreg` detector is meant for.
- **clean** — no injected anomalies at all, to measure pure false-positive
  behavior.

No network access required; useful for CI-style smoke checks of the harness
itself, not for publishable results (real anomalies in production metrics
rarely look like textbook synthetic fixtures).

### NAB (Numenta Anomaly Benchmark)

MIT-licensed, ~50 real + synthetic labeled series (server metrics, Twitter
volume, traffic, etc.) with hand-labeled anomaly windows.

```bash
python -m benchmarks.run --datasets nab --download-nab
```

`--download-nab` fetches the NAB repo zip (~100MB) from
`https://github.com/numenta/NAB/archive/refs/heads/master.zip`, streams it to
disk, and extracts *only* `data/**` and `labels/combined_windows.json` into
`benchmarks/data/nab/` (the full repo, including its analysis code and
generated reports, is not needed and not kept). Re-run without
`--download-nab` on subsequent invocations once it's downloaded. All NAB
groups are kept, including `artificialNoAnomaly` (all-negative series) — those
measure false-positive behavior on clean data rather than recall, which is a
useful signal in its own right. Each series is named `"<group>/<file>.csv"` so
results can be sliced by group.

### Yahoo S5 (Webscope)

**License-gated** — Yahoo requires a request through the [Yahoo Webscope
program](https://webscope.sandbox.yahoo.com/) before you can download it; it
cannot be fetched automatically. Once you have the extracted archive, point
`--yahoo-dir` at it:

```bash
python -m benchmarks.run --datasets yahoo --yahoo-dir /path/to/ydata-labeled-time-series-anomalies-v1_0
```

The loader (`datasets.load_yahoo`) handles the standard S5 layout:
`A1Benchmark/real_*.csv` and `A2Benchmark/synthetic_*.csv`
(`timestamp,value,is_anomaly`, with an integer-index `timestamp` column
synthesized onto a 1-hour grid), and `A3Benchmark`/`A4Benchmark`
(`timestamps,value,anomaly[,changepoint]`). A CSV whose columns can't be
interpreted is skipped with a warning rather than aborting the whole load.

## Detector matrix

The default sweep (`runner.DEFAULT_DETECTOR_MATRIX`) evaluates:

- `mad`, `zscore`, `iqr` with library defaults;
- the same three with `stabilization: clamp`, to measure whether winsorizing
  flagged points in later trailing windows actually improves recall/precision
  on sustained real incidents (its intended purpose) rather than just being a
  plausible-sounding idea;
- `autoreg` — resolved through `DetectorFactory` (registered since v0.52.0;
  an unknown detector type is skipped with a warning instead of failing the
  sweep — see `runner.available_detector_matrix`);
- `spectral_residual` — the benchmark-local SR implementation
  (`spectral_residual.py`), threshold `3.0`.

Restrict the sweep with `--detectors mad,iqr,...` (matches either the
display label or the underlying detector type).

## Metrics

Reported per (dataset, detector), averaged over every series (`score.py`):

- **`f1` / `event_f1`** — the detector's *native* flags (`is_anomaly` at its
  configured/default threshold) scored pointwise (`f1`) and point-adjusted
  (`event_f1`). This is "what you get out of the box," not the best-case
  number.
- **`f1_best` / `event_f1_best`** — best achievable F1 over a threshold sweep
  on the detector's continuous anomaly score (band-relative distance for the
  windowed detectors, saliency score for Spectral Residual). This isolates
  *ranking quality* from *threshold choice* — useful for comparing detectors
  whose native thresholds aren't calibrated against each other.
- **`pr_auc`** — average precision (area under the precision-recall curve)
  over the continuous score, threshold-free.
- **event / point-adjusted metrics matter here specifically because
  detectkit is alert-centric**: an alert fires once per incident (a
  `consecutive_anomalies`-length streak), not once per anomalous point. A
  pointwise F1 punishes a detector that correctly identifies an entire
  10-point incident but misses 2 points inside it just as harshly as one that
  misses the incident completely — which is not how the product (or its
  users) actually experience detection quality. Point-adjusted scoring (`tp`
  = "this incident had at least one flagged point somewhere inside it")
  matches how a human reads an alert history and is the standard the
  NAB/Yahoo literature converged on for exactly this reason.

All metrics return `0.0` on empty/degenerate input, matching the conventions
in `detectkit/autotune/scoring.py` (the harness's `score.py` does not import
that module — see the note in its docstring — but mirrors its behavior
intentionally, so a detectkit contributor reading both files sees the same
mental model).

## Results — NAB, full run (v0.53.0)

The first full NAB run (58 series, every group kept incl. the all-negative
`artificialNoAnomaly` set), `python -m benchmarks.run --datasets nab` at
detectkit **v0.53.0**. Remember the version caveat above: these numbers are
bound to the detector behavior of that release.

| detector | event_f1_best | f1_best | pr_auc | native_event_f1 |
|---|---|---|---|---|
| zscore (clamp) | **0.244** | **0.206** | **0.140** | 0.061 |
| autoreg | 0.235 | 0.184 | 0.136 | 0.070 |
| mad (clamp) | 0.234 | 0.194 | 0.137 | 0.035 |
| iqr (clamp) | 0.224 | 0.198 | 0.137 | 0.031 |
| mad | 0.217 | 0.184 | 0.127 | 0.035 |
| iqr | 0.210 | 0.182 | 0.120 | 0.032 |
| zscore | 0.173 | 0.190 | 0.110 | 0.076 |
| spectral_residual | 0.147 | 0.142 | 0.097 | 0.123 |

What the numbers established (each of these was a live design question):

- **`stabilization: clamp` improves every windowed detector on real data** —
  zscore +0.071, mad +0.017, iqr +0.014 event_f1_best. The v0.51.0 feature
  does what it was built for outside synthetic fixtures.
- **`autoreg` is the best un-stabilized detector** (0.235, second overall)
  — *after* the v0.53.0 numerical hardening. Before it (v0.52.x), float64
  overflow in the AR normal equations on large-valued series (~1e9) capped
  it at 0.203; centering/scaling each fit window and capping the clamp
  substitution to the observed window range recovered the difference. The
  dynamics detector earns its place on real data, not just on the `ar2`
  synthetic family.
- **Spectral Residual is weaker than everything else on both synthetic and
  NAB** (0.147, last on every ranking metric). The measure-first gate below
  stays closed: it remains a documented negative result, not a shipped
  detector. Its one bright spot — the best `native_event_f1` (0.123) — only
  says its default threshold is better calibrated, not that it ranks
  anomalies better (`pr_auc` is threshold-free and it is last there too).

Absolute NAB scores in the 0.2-0.3 range are normal for point/threshold
detectors without per-series tuning — NAB's own scoreboard leaders sit far
from 1.0. The value here is in the *relative* ordering under one harness.

## Autotune audit (2026-11-28, v0.67.2 + unreleased)

`python -m benchmarks.autotune_audit [--dataset product|nab] [--variants …]`
(`autotune_audit.py`, series from `product_synth.py`). Unlike the detector sweep
above, the audit scores **alerts**. Every variant's flags go through one
alert-rule simulation (consecutive rule, optionally OR-ed with the fraction
rule, one alert per incident until recovery). Alerts are judged on the held-out
**last 40 %** of each series; tuning only ever sees the first 60 %. The question
is how well a metric can be set up **with no labels**. Labels are rare in
monitoring with many indicators, so that is the case to build for.

**The `product` set** is synthetic, shaped like product metrics. It has 7
families × 4 hourly series of 14 weeks each, plus two 6-week 10-minute series:
- a daily curve with a night trough and a weekend dip, multiplicative noise,
  growth, a permanent level shift, sparse Poisson counts, a clean seasonal
  series, and a non-seasonal AR(1) control;
- `custom_cycle`, the synthetic twin of **Case C-002**: an hour-of-day rhythm
  times a custom 3-valued cycle key from the query, which restarts at random so
  no calendar lag finds it, plus a decoy key with no effect.

Incidents are 2–6 hour drops or surges. Each series records which keys
really drive it, so the audit also scores **key selection**.

| variant | recall | precision | F1 | false alerts / week | keys exact |
|---|---|---|---|---|---|
| `default_mad` (library defaults) | 14% | 19% | 0.16 | 0.30 | — |
| `template_mad` (`dtk init`: one-day window) | 15% | 34% | 0.21 | 0.14 | — |
| `autotune_unsup` (no labels, keys declared) | 8% | 100% | 0.14 | 0.00 | 4/30 |
| `autotune_sup` (the head's incidents as labels) | 42% | 10% | 0.16 | 2.00 | 5/30 |
| `autotune_unsup_win2m` (window pinned to 2 months) | fails on every series | | | | |
| `hand_mad_2m` (2-month window, the true keys as separate groups) | 23% | 38% | 0.28 | 0.19 | 30/30 (given) |
| `hand_mad_2m_conj` (the same, keys as one conjunction) | 27% | 80% | 0.40 | 0.04 | 30/30 (given) |
| `recipe_autoreg_share` (autoreg, threshold 3, + fraction rule) | 41% | 46% | 0.43 | 0.23 | — |
| `recipe_acf_share` (calendar period by ACF → same-phase baseline) | 73% | 83% | 0.78 | 0.07 | — |
| `recipe_keys` (label-free key selection → keyed baseline) | 61% | 93% | 0.73 | 0.02 | 26/30 |
| `recipe_keys_share` (+ fraction rule) | **87%** | **93%** | **0.90** | 0.03 | 26/30 |
| `engine_profile` (the shipped `dtk autotune --engine profile`, end to end) | 87% | 95% | **0.91** | 0.02 | 26/30 |

**The C-002 twin (`custom_cycle`) alone,** as recall / false alerts per week:
- `autotune_unsup`: 0 % / 0.00. It dropped both real keys and chose a 100-point window.
- `hand_mad_2m` (separate groups): 0 % / 0.00.
- `hand_mad_2m_conj`: 67 % / 0.00.
- `recipe_acf_share`: 25 % / 0.18. A calendar period can't see the custom key.
- `recipe_keys_share`: **100 % / 0.04**. It chose `hour × cycle_day` and rejected the decoy.

**NAB (58 series, the same protocol):**

| variant | recall | precision | F1 | false alerts / week |
|---|---|---|---|---|
| `default_mad` | 23% | 10% | 0.14 | 11.05 |
| `autotune_unsup` | 12% | 26% | 0.16 | 0.75 |
| `autotune_sup` | 20% | 10% | 0.13 | 15.12 |
| `recipe_autoreg_share` | 18% | 16% | 0.17 | 2.22 |
| `recipe_acf_share` | 24% | 18% | **0.21** | 2.46 |
| `recipe_keys_share` | 22% | 18% | 0.20 | 1.87 |

**One real production project (Case C-002's environment, private data).**
It has 8 seasonal metrics at a 10-minute grid with about 6 weeks of history,
hand-configured with an hour key. There are no labels, so only key choice and
alert volume can be compared. The script and the per-metric table live in the
private repository.
- **Autotune reproduces the case.** It dropped seasonality on 6 of 8 metrics
  and chose windows of 17–40 hours.
- **Label-free selection keeps the hand-chosen hour key on all 8** and adds
  day of week on 4.
- **The keyed recipe with the fraction rule is quieter.** It fires 0.8–2.5
  alerts a week per metric, against 1.2–6.2 for the hand configs, and 75–100 %
  of its alerts coincide with a hand-config alert.
- The set is narrow and hand-picked, so it can't stand in for bulk-onboarded
  metrics.

What it established:

- **Unsupervised autotune is quiet, and it is quiet because it is blind.** It
  caught 8 % of the product incidents and chose the right keys on 4 of 30
  series. On 26 it dropped a key that drives the series. Declaring the columns
  made no difference. This is Case C-002: important keys rejected, then a
  window too short for any group.
- **The cause is structural.** `window_grid` caps every window at
  `n // (folds + 1)`, the cross-validation budget. That is about 235 points on
  14 weeks of hourly history. A seasonal group fills only at
  `min_samples_per_group × cardinality` points: 240 for `hour`, 720 for
  `hour × cycle_day`, 1 680 for `hour × day_of_week`. So the seasonality search
  scores every grouping on a window where it falls back to the global band, and
  rejects it.
- **Pinning the production window doesn't rescue it.** With
  `fixed_params: {window_size: <2 months>}`, autotune fails on every series: 5
  folds can't fit the context the window needs.
- **Supervised autotune overfits a few labels.** It mostly chose
  `consecutive_anomalies: 1`, which gave 2 false alerts a week on the product
  set and 15 on NAB.
- **Separate seasonality groups hardly correct a strong multiplicative rhythm.**
  With the right keys and a 2-month window, `[[hour], [cycle_day]]` left the
  MAD band about 2.7× the value wide on the C-002 twin, with zero flags. The
  same keys as one conjunction, `[[hour, cycle_day]]`, gave a 0.4× band. Hand
  configs written with separate groups are much blunter than they look.
- **Keys can be chosen without labels.** The series is decomposed into a
  causal one-week level plus a deviation, in log space (square-root for
  counts). A greedy search then adds a key as a new additive component, or
  merges it into the last one. A move is kept only if the median of the same
  combination over a sample-sufficient lookback cuts the held-out residual
  scale by at least 5 %.
  - It was exact on 26 of 30 series and never took the decoy.
  - The 4 misses are all `low_volume`: a weekend dip lost in Poisson noise.
  - The lookback it needs is 2–8 weeks, set by sample sufficiency, not by
    search. That matches the roughly 2-month windows used in production.
- **A keyed baseline beats the windowed multipliers.** The prediction is the
  trailing weekly level plus each component's median over past points of the
  same combination, with clamp, online and causal. It reached 94–100 % recall
  on the seasonal families at ≤ 0.1 false alerts a week. The best hand-written
  windowed config with the true keys reached 0.40 F1. This is the new evidence
  the MEDIFF decision below asked for.
- **The fraction rule adds recall wherever flags are intermittent.** It added
  +26 points for the keyed recipe and +27 for autoreg, at a small false-alert
  cost. This is the Yandex lesson: the alert rule matters as much as the
  detector.

**Caveat.** The product set and both recipes were written together, so the
product numbers can flatter the recipes. The C-002 twin follows the
maintainer's description of a real case, not its data. NAB is the independent
check: there the recipes lead on F1 (0.20–0.21 against 0.16) but raise 2–3×
more false alerts than unsupervised autotune, and nothing is good in absolute
terms. Real series exported from production are the deciding evidence.

## Correlation audit (2026-12-01, RFC 0002 phase 0)

`python -m benchmarks.correlation_audit [--seeds 8] [--extra 0 30] [--cold-weeks 2]`
(`correlation_audit.py`, products from `correlation_synth.py`). The question: when
several metrics break at once, how should their alerts become incidents, and can
statistics tell a slice from a genuinely related metric? It answers for RFC 0002 and
is the synthetic twin of **Case C-003**.

**A synthetic product** is 13 ten-minute metrics over 8 weeks:
- two families, each a total plus partition slices of unequal shares:
  - one with two slices (0.88 / 0.12);
  - one with three slices (0.6 / 0.3 / 0.1);
  - each total is the exact sum of its slices;
- a ratio built on one total;
- three cross-measure activity metrics driven by the same latent activity;
- two independent metrics;
- two metrics sharing a source table.

The injected events are the truth:
- **activity drops** (2 a week), which move every activity metric;
- **slice drops**, which move the slice and its total;
- **provider outages**;
- **single-metric moves** at random times, overlapping anything;
- **source outages**, which take two metrics to no-data together;
- **background life**: every non-derived metric moves on its own about twice a week.

`--extra 30` adds 30 independent metrics to grow the pool the way automatic onboarding
would.

Every metric runs the label-free keyed baseline (`hour` key, threshold 4) and a 3-point
consecutive rule; a no-data streak alerts too. **Alerts are the unit**, since alerts are
what people get. Links are learned on the first 4 weeks, and alerts are grouped and
scored on the last 4. Five grouping methods:
- `none`: today, every alert alone;
- `time`: merge whatever overlaps in time (± 2 points);
- `lineage`: merge only within a family or a source table;
- `learned`: merge overlapping alerts whose metrics have a learned co-anomaly link,
  with no lineage;
- `lineage+learned`: the RFC's design. Structure merges within families and sources,
  learned links merge across them, and links are never learned inside a family.

The scores:
- pairwise precision / recall / F1 of "these two alerts are one event";
- incidents per event;
- messages per alert;
- **derived confusion**: the share of learned links that are structural, i.e. false
  evidence;
- the share of the true cross-measure links found.

8 products, 13 metrics:

| method | pair precision | pair recall | pair F1 | incidents per event | messages / alerts | derived confusion | cross-measure links found |
|---|---|---|---|---|---|---|---|
| `none` | 1.00 | 0.00 | 0.00 | 1.97 | 1.00 | — | — |
| `time` | 0.86 | 0.97 | 0.91 | 1.02 | 0.43 | — | — |
| `lineage` | 0.94 | 0.28 | 0.43 | 1.32 | 0.66 | — | — |
| `learned` | 0.92 | 0.93 | 0.92 | 1.05 | 0.50 | 30/176 = 17% | 96% |
| `lineage+learned` | 0.92 | 0.97 | **0.94** | 1.02 | 0.48 | **0/154 = 0%** | 95% |

The same products grown to 43 metrics (`--extra 30`):

| method | pair precision | pair recall | pair F1 | incidents per event | messages / alerts | derived confusion | cross-measure links found |
|---|---|---|---|---|---|---|---|
| `none` | 1.00 | 0.00 | 0.00 | 1.26 | 1.00 | — | — |
| `time` | **0.18** | 0.98 | 0.31 | 1.00 | 0.28 | — | — |
| `lineage` | 0.80 | 0.28 | 0.42 | 1.08 | 0.85 | — | — |
| `learned` | 0.74 | 0.92 | 0.82 | 1.02 | 0.76 | 31/275 = 11% | 94% |
| `lineage+learned` | 0.74 | 0.97 | **0.83** | 1.01 | 0.75 | **0/251 = 0%** | 95% |

Cold start: 13 metrics, links learned on 2 weeks, of which only 1 is past the detector's
warm-up:

| method | pair precision | pair recall | pair F1 | incidents per event | messages / alerts | derived confusion | cross-measure links found |
|---|---|---|---|---|---|---|---|
| `time` | 0.86 | 0.97 | 0.91 | 1.02 | 0.43 | — | — |
| `lineage` | 0.94 | 0.28 | 0.43 | 1.32 | 0.66 | — | — |
| `learned` | 0.94 | 0.39 | 0.48 | 1.47 | 0.73 | 11/49 = 22% | 28% |
| `lineage+learned` | 0.93 | 0.57 | **0.66** | 1.20 | 0.59 | 0/36 = 0% | 28% |

The "looks derived" lint flags residual corr ≥ 0.95, or containment in ≥ 99 % of points
with a stable share. 8 products:

| pair kind | slice share | flagged | median residual corr |
|---|---|---|---|
| not structural | — | 1/528 | 0.18 |
| other structural (siblings, ratio) | — | 0/56 | 0.32 |
| slice ↔ its total | 0.88 | 8/8 | 0.99 |
| slice ↔ its total | 0.60 | 0/8 | 0.85 |
| slice ↔ its total | 0.30 | 0/8 | 0.61 |
| slice ↔ its total | 0.12 | 0/8 | 0.53 |
| slice ↔ its total | 0.10 | 0/8 | 0.35 |

What it shows:
1. **"Merge whatever overlaps" does not scale.**
   - At 13 metrics it looks fine (F1 0.91).
   - At 43, its precision falls to 0.18: unrelated events that happen at the same time
     get merged into one incident.
   - So time overlap alone must never merge. It may only *show* "also anomalous now".
2. **Learned links keep their precision as the pool grows** (F1 0.92 → 0.82). But
   without lineage, **11–22 % of them are structural**: a total "discovered" to move
   with its own slice. That is the false evidence RFC 0002 exists to prevent. With
   lineage, 0 %, and grouping is as good or better.
3. **Lineage is what works on day one.** On a fresh pool (one week of history), learned
   links find 28 % of the cross-measure relations. Lineage still groups every family and
   source, so the RFC's design scores F1 0.66 against 0.48. Automatic onboarding adds
   metrics with no history, so this is its normal state.
4. **Lineage alone is precise but fragmented** (recall 0.28). Cross-family links are
   needed. They are learned or declared, never assumed from time.
5. **The lint is a net, not the guarantee.** It catches the dominant slice (0.88 share,
   8/8) and misses every slice at 0.6 or below (0/32), with 1 false positive in 528
   unrelated pairs. Same picture as C-003's real series (0.998 vs 0.84).

## Detection speed (2026-12-11, v0.94.0)

`detect_speed.py` times the detect step as `dtk run` drives it: each batch loads
the detector's context window, then the points it scores. The data is a synthetic
10-minute series with a daily and weekly rhythm, spikes and gaps. There are two
workloads: one scheduled run (one new point) and one month of history in the
default 1000-point batches. Measured on one aarch64 core, v0.93.0 (per-point
loop) against v0.94.0 (batched, context skipped). Results are identical, bit for
bit.

| Config | Context | Scheduled run | Month backfill |
|---|---|---|---|
| MAD, 30-day window, hourly key | 4 428 | 1.11 s → < 0.01 s | 7.6 s → 0.6 s |
| MAD, 30-day window, exp. weights, hourly key | 4 320 | 1.17 s → < 0.01 s | 7.7 s → 2.9 s |
| Z-Score, 7-day window, detrend + weights | 1 008 | 0.08 s → < 0.01 s | 0.9 s → 0.5 s |
| IQR, 1-day window | 144 | < 0.01 s → < 0.01 s | 0.1 s → < 0.1 s |
| MAD, 7-day window, clamp | 2 016 | 0.15 s → 0.11 s | 1.2 s → 0.7 s |
| `profile` output: baseline mode + clamp + log | 18 144 | 2.39 s → 1.42 s | 12.7 s → 7.6 s |

What the numbers say:
- **Scheduled runs gained the most.** Before v0.94.0 every run scored its whole
  context window (about a month of points for a 30-day window), and the detect
  step then dropped those results. Without stabilization nothing depends on
  scoring them, so they are skipped.
- **Recency weights cost more than uniform ones.** Uniform weights need two
  order statistics per window, which `np.partition` gives in O(n). Weighted
  percentiles need a full stable sort to place the cumulative weights.
- **`stabilization: clamp` gains least.** Each flag changes the history after it,
  so a block is accepted only up to its first flag and the rest is recomputed.
  The context can't be skipped either, because its flags build the history.
- **`dtk autotune` gained 10–15 %** on two months of 10-minute data: `profile`
  7.2 s → 6.6 s, `search` 47.5 s → 40.0 s. A third of a `search` run is
  `autoreg`'s per-point refit, and every candidate still builds one Python
  result per point. Both are listed as known gaps.

Reproduce: `PYTHONPATH=. python benchmarks/detect_speed.py` on each checkout
(`--old` for one that predates `score_from`).

## Detection speed, part 2: autoreg and clamp (2026-12-12, v0.101.0)

v0.94.0 left two gaps: `autoreg` refit one point at a time, and under
`stabilization: clamp` every flag restarted a 4-row block. A candidate that flags
half its points (autotune tries many) then ran **2–3× slower than the old
per-point loop**. v0.101.0 fits `autoreg` in blocks, and after a clamp it scores
points one at a time with the loop's own step until a run of unflagged points
lets blocks pay off again. Results are identical, bit for bit: the randomized
parity tests, 132 configs compared against v0.100.0's output (about 35 000
flags), and the same autotune winner and score below.

`detect_speed.py`, v0.100.0 → v0.101.0 (one aarch64 core):

| Config | Context | Scheduled run | Month backfill |
|---|---|---|---|
| `autoreg` defaults (window 200, clamp) | 405 | 17 ms → 13 ms | 0.3 s → 0.1 s |
| `autoreg`, window 1008, 8 lags | 2 024 | 153 ms → 108 ms | 1.2 s → 0.8 s |
| MAD, 7-day window, clamp | 2 016 | 100 ms → 99 ms | 0.7 s → 0.7 s |
| `profile` output: baseline mode + clamp + log | 18 144 | 1.39 s → 1.27 s | 7.1 s → 6.7 s |

The other configs are unchanged. Autotune candidates that flag densely
(two months of 10-minute data, clamp, seasonality groups, recency weights):

| Candidate | Flags | v0.100.0 | v0.101.0 | Per-point loop |
|---|---|---|---|---|
| MAD, window 1008 | 5 213 | 4.61 s | 1.41 s | 1.35 s |
| IQR, window 240 | 2 399 | 1.46 s | 0.73 s | 0.67 s |
| Z-Score, window 240 | 3 425 | 1.15 s | 0.47 s | 0.48 s |

`autotune_speed.py` (the same two months; `search` gets 12 injected spikes as
labels): **`search` 30.3 s → 20.2 s**, `profile` 4.4 s → 4.0 s, the same winner
(`mad`, id `cc8d89067399`, score `0.7223044913727028`) in both. In `search`, the
dense-flag MAD candidates went from 10.6 s to 6.2 s and the 17 `autoreg`
candidates from 9.8 s to 4.9 s.

What is left:
- **A scheduled run under clamp re-scores its whole context.** The `profile`
  engine's output loads 18 144 points of context per run, and each one's flag
  shapes the history after it, so none can be skipped. Reading the clamp history
  back from `_dtk_detections` instead would make this nearly free, but it changes
  which points an incremental run flags (to what a continuous run flags), so it
  needs its own decision.
- **Large-window `autoreg` fits are BLAS-bound.** At window 1008 the Gram product
  alone is ~9 µs per point; exactness rules out a cheaper formula.
- **Dense flags run at the loop's speed**, because each point after a clamp needs
  the one before it.

Reproduce: `PYTHONPATH=. python benchmarks/detect_speed.py` and
`PYTHONPATH=. python benchmarks/autotune_speed.py search|profile` on each checkout.

## MEDIFF: declined without implementation

The same Yandex article that motivated `stabilization: clamp` and the
`autoreg` detector also describes **MEDIFF** — a detector whose baseline is
conditioned on seasonal keys (compare against the median of *comparable*
past points, not all past points). It was declined without even a
benchmark-local implementation (reopened by the autotune audit above, which
measured a benchmark-local seasonal baseline): detectkit's windowed detectors already have
exactly that mechanism as **per-group seasonality multipliers**
(`seasonality_components` in `WindowedStatDetector` — per-key center/scale
corrections on top of the global window statistics), so a MEDIFF port would
duplicate an existing, autotunable feature under a new name rather than add
detection power. Revisit only with evidence that the multiplier form
measurably underperforms a dedicated conditioned-baseline detector on a
labeled benchmark.

## Spectral Residual: a measure-first gate

`spectral_residual.py` implements the Spectral Residual saliency algorithm
(Ren et al., KDD 2019) in pure numpy. **It is not part of the detectkit
library** — it lives only in this benchmark directory, evaluated here to
decide *whether it should ever become one*. If it doesn't clear a meaningful
bar over `mad`/`zscore`/`iqr` (with or without `stabilization: clamp`) and the
`autoreg` detector, on real labeled benchmarks, it stays exactly
where it is: a documented negative (or marginal) result, not a shipped
feature. If it does show a real edge, that is the evidence needed to propose
it as a genuine `WindowedStatDetector`-style addition (see
`.claude/rules/contributing.md` → "Add a statistical detector").

## Output

Every run writes two files into `--out` (default `benchmarks/results/`,
gitignored):

- `<timestamp>-results.json` — full per-series rows plus per-(dataset,
  detector) aggregates, and `detectkit_version` (`detectkit.__version__`).
  **Results are only meaningful together with the version that produced
  them** — detector behavior changes across releases (this is explicitly
  allowed; see the project's "breaking changes OK" policy), so a results file
  from one version is not directly comparable to another without checking
  what changed in `CHANGELOG.md`.
- `<timestamp>-results.md` — the same aggregates as a markdown table per
  dataset (also printed to stdout).

## Files

- `datasets.py` — `LabeledSeries` + the three dataset providers.
- `score.py` — pure-numpy scoring metrics (no detectkit import — stands alone).
- `spectral_residual.py` — the benchmark-local SR implementation.
- `runner.py` — wires a `LabeledSeries` + detector config through
  `DetectorFactory`/`detectkit.autotune.crossval.predictions_from_results` (or
  the local SR module) into scored results, and aggregates them.
- `run.py` — the `python -m benchmarks.run` CLI.
- `product_synth.py` / `autotune_audit.py` — the autotune audit (product-shaped series, alert-level scoring).
- `correlation_synth.py` / `correlation_audit.py` — the correlation audit (RFC 0002 phase 0).
- `detect_speed.py` — detect-step timing on production-shaped workloads (scheduled run, month backfill).
- `autotune_speed.py` — `dtk autotune` timing by candidate kind (`search` / `profile` engine).

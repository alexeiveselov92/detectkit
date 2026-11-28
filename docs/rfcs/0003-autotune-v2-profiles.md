# RFC 0003 · Autotune v2: built for no labels — choose keys, size the lookback, stop searching

**Status:** Accepted (2026-11-28) · **Epic:** — · **Cases:** C-002

## Problem

The goal is to treat a product's metrics the way engineers treat tests. Every
key metric carries a monitor that is right out of the box, so the alert channel
shows the product's state, and later the anomaly clusters do too (RFC 0002).
Batches of metrics will be set up on autopilot. They will have **no labels**: in
monitoring with many indicators, metrics only correlate with product processes,
and nothing about them is proven without an experiment. Today's autotune was
built from the other end, around labels, and on the no-label path it fails.

**Case C-002** (generic form): an hourly metric with a strong hour-of-day rhythm
and a custom 3-valued cycle key from the query, sometimes with day of week too.
Hand configs use a window of about 2 months. On it, autotune rejected the keys
that matter and then picked a window too short for any seasonal group to fill.

The audit in `benchmarks/README.md` ("Autotune audit") scores alerts on a
held-out tail. It reproduces C-002 and measures the rest:

1. **No-label autotune is quiet because it is blind.** It caught 8 % of
   incidents on product-shaped series and chose the right keys on 4 of 30. On
   the C-002 twin it dropped both real keys and caught nothing.
2. **The window cap makes seasonality impossible.** `window_grid` caps every
   window at `n // (folds + 1)`, about 235 points on 14 weeks of hourly data. A
   group needs `min_samples_per_group × cardinality` points: 240 for `hour`, 720
   for `hour × cycle_day`, 1 680 for `hour × day_of_week`. The seasonality
   search therefore scores every grouping on a window where it can't engage, and
   rejects it.
3. **Pinning the production window doesn't help.** With a 2-month
   `fixed_params.window_size`, autotune errors out: cross-validation can't fit
   the context.
4. **Labels make it overfit.** A few labeled incidents push it to
   `consecutive_anomalies: 1`, which gave 2 false alerts a week on the product
   set and 15 on NAB.
5. **Separate seasonality groups are weak, even when written by hand.** With the
   right keys and a 2-month window, `[[hour], [cycle_day]]` left the MAD band
   about 2.7× the value wide on the C-002 twin, with zero flags. One conjunction
   of the same keys gave a 0.4× band. The multiplier form corrects each group
   against global statistics that a strong rhythm has already inflated.

## Prior art

- **Yandex Go** (Monium/Taxi, [habr 1035520](https://habr.com/ru/companies/yandex/articles/1035520/),
  where `autoreg` and `clamp` came from) runs at scale **with no per-metric
  tuning**:
  - `autoreg_stable` for metrics without a rhythm, and a seasonal method (MEDIFF:
    compare against comparable past points) for seasonal ones;
  - threshold fixed at 3σ;
  - a 300-point local-variance window;
  - an alert rule of "≥ X % of points anomalous over N minutes";
  - direction set by hand.

  Only 3 of 184 alerts were hand-tuned. They don't say how keys or periods are
  chosen, and that is the gap C-002 falls into.
- The MEDIFF decision of 2026-07-10 ("our multipliers already do this") is
  **reopened**. The audit shows the multiplier form fails on the history it
  needs and on strong multiplicative rhythms, even with the right keys.

## Design

Autotune becomes **profile → choose keys → recipe → calibrate**. Every step is
label-free, deterministic, fast (well under a second per metric in the audit) and
written to the decision log. Labels, when they exist, only adjust sensitivity at
the end.

1. **Profile:**
   - **value type:** counts (non-negative integers, small median) get a
     square-root (Anscombe) transform; positive continuous values get a log;
     anything else stays raw;
   - trend, level shifts (the existing checks), gaps, history length.
2. **Choose the seasonal keys, label-free.**
   - **Candidates:** the calendar keys derived from the timestamp (`hour`,
     `day_of_week`, …) **plus every custom key** the query provides
     (`query_columns.seasonality`). Declaring keys is no longer required for the
     calendar ones.
   - **Decomposition:** the history becomes a causal one-week level plus a
     deviation, in transformed space.
   - **Greedy search:** add a key as a new **additive component**, or merge it
     into the last component (a conjunction). This is today's move set, with a
     different score.
   - **Score:** the robust scale of the deviation left after the components, on
     held-out points. Each component's estimate at a point is the median over
     past points of the same key combination, within a lookback sized for
     sample sufficiency. A move is kept only when it cuts the scale by ≥ 5 %. A
     combination too fine for the history falls back to the coarser model by
     construction, so the search can't pick something it can't fill.
   - **Audit result:** exact keys on 26 of 30 product series; the decoy was
     never taken; the C-002 twin got `hour × cycle_day`.
3. **Recipe:**
   - **Keys were chosen → a new `seasonal` detector.** The prediction is the
     trailing weekly level plus each component's same-combination median over
     its lookback. The scale is a robust trailing MAD of the residuals (about
     300 points), with a Poisson floor for counts. `clamp` is on by default.
     Calendar periods and custom keys are the same mechanism. The **lookback is
     derived, not searched**: about 8 samples per combination, between 2 and 8
     weeks. That matches the roughly 2-month hand windows.
   - **No keys → `autoreg`** with its defaults (clamp on), threshold 3.
   - **Too little history** → `autoreg` now, with a note to rerun once enough
     history has accumulated.
4. **Default alert rule:** `consecutive_anomalies: 3` OR-ed with the fraction
   rule over about 4 hours at 50 %, scaled to the interval. In the audit it
   added about 26 points of recall at a small false-alert cost.
5. **Calibrate only sensitivity.**
   - **No labels:** pick the threshold that meets a stated **false-alert
     budget** replayed over the history (for example ≤ 1 a week).
   - **With labels:** they may lower the threshold, but only within that
     budget, so overfitting to `consecutive: 1` is impossible.
6. **Backtest as the metric's status:** what the chosen config would have done
   over the history. That is alerts a week, the longest quiet stretch, and the
   incidents caught when labels exist. It shows in `dtk ui`, the platform and
   the MCP before anything is applied, so "every metric is a test" becomes
   visible.

### Contracts

- **`seasonal` is a new detector type.** It gets its own `detector_id` only
  where it is used. No existing config changes.
- **The new engine is opt-in first:** `dtk autotune --engine profile` /
  `autotune: {engine: profile}`. Autotune writes a *new* `__tuned_<id>.yml` and
  never edits the metric, so the engine changes recommendations, never what
  runs. The default switches only once real exported series agree, with a
  changelog note.
- `dtk tune`'s Autotune mode and the platform's `run_autotune` share
  `autotune/runner.py`, so they get the engine through the same seam. The
  cockpit needs a TS port of `seasonal`, parity-checked like the others.
- **Independent of the engine:** the cockpit and the docs should warn that
  separate groups correct a strong multiplicative rhythm poorly, and suggest a
  conjunction (finding 5). This could ship before everything else.

## Alternatives considered

- **Fix today's search** by lifting the fold cap and adding a period search.
  The objective stays ungrounded without labels, it still overfits with them,
  and the multiplier form stays weak. It could survive as an "explore" mode.
- **Heavier models** (Prophet, TimesFM, transformers), declined on 2026-07-10:
  cost, opacity, no evidence. Still declined.
- **Spectral residual:** measured weaker. Still declined.
- **Calendar-period detection by ACF alone:** it was the first prototype
  (`recipe_acf_share`). It is good on calendar rhythms but blind to custom keys:
  25 % recall on the C-002 twin against 100 %.

## Open questions

1. **Real data.** Export 2–3 series (aggregated values plus their key columns)
   into `detectkit-private/cases/data/`, so the audit runs on them. This is the
   deciding evidence. The synthetic set and the recipes were written together.
2. **Weak keys in sparse counts.** The 4 selection misses are a weekend dip
   lost in Poisson noise. Accept that, or let the threshold adapt to the
   sample?
3. **Holidays and one-off days:** skip `is_holiday` points in the
   same-combination median, or treat holiday as a key?
4. **The false-alert budget default:** per metric, or project-level, since it
   is really about the people reading the channel?
5. **Direction:** can the profile suggest it, from `ai_context`, tags, or the
   value type?

## Phases

- [x] Phase 0 — the audit harness, the C-002 twin and the first numbers
  (`benchmarks/autotune_audit.py`).
- [ ] Phase 1 — the `seasonal` detector: Python, TS port + parity, benchmark rows
  (product, NAB, exported cases). Usable by hand in YAML and in `dtk tune`. Plus
  the separate-groups warning.
- [ ] Phase 2 — `autotune --engine profile`: profile, label-free key selection,
  recipe, budget calibration, backtest in the decision log. Opt-in.
- [ ] Phase 3 — the backtest as a metric status in `dtk ui`, the platform and the MCP.
- [ ] Phase 4 — switch the default engine once the exported cases agree.

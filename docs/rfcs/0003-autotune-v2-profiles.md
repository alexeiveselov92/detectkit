# RFC 0003 · Autotune v2: profile the series, pick a recipe, stop searching

**Status:** Draft · **Epic:** — · **Cases:** pending (the maintainer is collecting 2–3)

## Problem

The goal is to treat a product's metrics the way engineers treat tests. Every
key metric carries a monitor that is right out of the box, so the alert channel
shows the product's state, and later the anomaly clusters do too (RFC 0002).
That needs setup to be automatic and good. Today `dtk autotune` is neither.

The audit in `benchmarks/README.md` ("Autotune audit") ran today's engine on 32
product-shaped synthetic series and on 58 NAB series. It scores alerts on a
held-out tail. What it found:

1. **Without labels, autotune is quiet because it is blind.** The unsupervised
   objective (flag budget, band sharpness, separation) pushes the threshold up
   and the band wide. On product-shaped series it caught 8 % of incidents. Most
   metrics have no labels, so this is the common path.
2. **Seasonality never engages.** The windowed detectors model seasonality as
   per-group multipliers inside a trailing window. A group fills only when the
   window holds `min_samples_per_group × cardinality` points: 240 for `hour`
   and 1 680 for `hour × day_of_week`. The window search, however, is capped at
   `n // (folds + 1)` by the cross-validation budget. On 8 weeks of hourly data
   the cap is about 134 points. Autotune therefore lands on a 100-point window,
   and the seasonality search can never be right. `hour × day_of_week` needs
   about 60 weeks of history before it can even be evaluated. This is where the
   window and seasonality problems people see come from.
3. **Seasonality must be declared.** The search only chooses among
   `seasonality_columns` the author listed. It never finds a period in the
   data.
4. **With labels, it overfits.** Given two or three labeled incidents, it picks
   `consecutive_anomalies: 1` and a low threshold. That gave 71 % recall at
   4.5 false alerts a week on the product set, and 15 a week on NAB.
5. **The detector-type vote is weakly grounded.** On NAB the detector types
   differ by only a few points. Clamp and the alert rule matter more than the
   type.

## Prior art

- **Yandex Go** (Monium/Taxi, [habr 1035520](https://habr.com/ru/companies/yandex/articles/1035520/),
  where `autoreg` and `clamp` came from) runs anomaly detection at scale
  **without per-metric tuning**:
  - `autoreg_stable` for metrics without a clear rhythm, and a whole-history
    seasonal method (MEDIFF) for seasonal ones;
  - threshold fixed at 3σ;
  - a 300-point window for the local variance;
  - an alert rule of "at least X % of points anomalous over the last N
    minutes" (their example: 30 min, 30 %);
  - direction set by hand.

  Only 3 of 184 alerts were hand-tuned, and those settings went unrevisited for
  six months. They do not describe how they pick the period or the window.
- The audit's prototype of that design is `recipe_profile_share`. On
  product-shaped series it reached 86 % recall, 88 % precision and 0.10 false
  alerts a week, against autotune's 8 % / 88 % / 0.01. On NAB its F1 was 0.21
  against autotune's 0.16, but with about three times more false alerts.
- The MEDIFF decision of 2026-07-10 ("our multipliers already do this") is
  reopened on that evidence. The multiplier form is fine as math. It fails on
  the history it needs.

## Design

Autotune stops being a search problem and becomes **profile → recipe →
calibrate**. Every step is deterministic, cheap (well under a second per
metric) and explained in the decision log.

1. **Profile** the history the metric already has in `_dtk_datapoints`:
   - **value type:** counts (non-negative integers, small median) get a
     square-root (Anscombe) transform; positive continuous values get a log;
     anything else stays raw;
   - **period:** autocorrelation at the daily and weekly lag after a one-week
     moving-average detrend. The weekly period is preferred when it is about as
     strong as the daily one and there are at least 3 weeks of history. The
     declared `seasonality_columns` are not needed;
   - **trend and level shifts:** the existing `trend_present` and
     `detect_level_shift` checks;
   - **coverage:** gaps, how much history there is, and the interval.
2. **Recipe** from the profile:
   - **A period was found → a new `seasonal` detector.** It computes the
     residual against the median of the same phase over the last *K* periods
     (default 4), in the transformed space. The scale is a robust trailing MAD
     of the residuals over about 300 points, with a Poisson floor for counts.
     `clamp` is on by default. It needs `K × period` history and no window
     search.
   - **No period → `autoreg`** with its defaults (clamp on), threshold 3.
   - **Too little history** for either → `autoreg`, with a note to rerun
     autotune once enough history has accumulated.
3. **Alert rule by default:** `consecutive_anomalies: 3` OR-ed with the fraction
   rule over about 4 hours at 50 %, scaled to the interval. In the audit the
   fraction rule added 23–28 points of recall at a small false-alert cost.
4. **Calibrate only sensitivity.**
   - **Without labels:** pick the threshold that meets a stated **false-alert
     budget**, for example at most one alert a week replayed over the history,
     instead of a sharpness heuristic.
   - **With labels:** the labels may lower the threshold or the rule, but only
     within that budget. Overfitting a few incidents to `consecutive: 1` is
     ruled out by construction.
5. **Backtest as the metric's status.** The run reports what the chosen config
   would have done over the history: alerts a week, the incidents it caught
   when labels exist, and the longest silence. That makes "every metric is a
   test" visible in `dtk ui`, the platform and the MCP, before anything is
   applied.

### Contracts

- **The `seasonal` detector is a new type.** It gets its own `detector_id` only
  where it is used. No existing config changes.
- **The new engine is opt-in at first:** `dtk autotune --engine profile` or
  `autotune: {engine: profile}`. Autotune already writes a *new* file
  (`__tuned_<id>.yml`) and never edits the metric, so the engine changes only
  what is recommended, never what runs. The default switches to the new engine
  only once the real cases agree, and with a changelog note.
- `dtk tune`'s Autotune mode and the platform's `run_autotune` share
  `autotune/runner.py`, so they get the new engine through the same seam. The
  cockpit needs a TS port of the `seasonal` detector, parity-checked against
  the golden vectors, like the other detectors.

## Alternatives considered

- **Fix the search** by lifting the fold cap on the window and adding a period
  search. Worth doing for the old engine, and the search could survive as an
  optional "explore" mode. But it keeps an expensive objective that still
  overfits labels and has no grounding without them.
- **Heavier models** (Prophet, TimesFM, transformers). These were declined on
  2026-07-10: cost, opacity, and no benchmark evidence. Still declined.
- **Spectral residual.** Measured weaker on both synthetic data and NAB. Still
  declined.

## Open questions

1. **Real cases.** The maintainer has 2–3 metrics where autotune failed. They
   go into `detectkit-private/cases/` and get synthetic twins here. This is the
   deciding evidence: the product set and the prototype were written together.
2. **Holidays and one-off days.** Should the same-phase median skip days
   flagged `is_holiday`, or does a larger *K* make that unnecessary?
3. **Multi-detector metrics.** Should the recipe add a `manual_bounds` floor
   when the profile shows a hard physical limit (counts can't go below 0)?
4. **The false-alert budget default.** One a week per metric, or a project-level
   setting, since the budget is really about the people reading the channel?
5. **Direction.** Yandex sets direction by hand. Can the profile suggest it, for
   example "drops matter" for revenue-like metrics, from `ai_context` or tags?

## Phases

- [x] Phase 0 — the audit harness and its first numbers (`benchmarks/autotune_audit.py`).
- [ ] Phase 1 — the `seasonal` detector: Python, TS port + parity, benchmark rows on
  product, NAB and the case twins. Usable by hand in YAML and in `dtk tune`.
- [ ] Phase 2 — `autotune --engine profile`: profile, recipe, budget calibration,
  backtest in the decision log. Opt-in.
- [ ] Phase 3 — the backtest as a metric status in `dtk ui`, the platform and the MCP.
- [ ] Phase 4 — switch the default engine, once the cases agree.

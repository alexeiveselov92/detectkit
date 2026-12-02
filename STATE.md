# State — 3 December 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.73.0** on PyPI and as the image `ghcr.io/alexeiveselov92/detectkit:0.73.0`,
  tagged on a green `main`. Five releases this session (0.69.0 → 0.73.0), each after green
  CI on the PR, the release PR and `main`.
- Everything new is **opt-in or read-only**. Configs without a `lineage` block load and
  behave as in 0.68.0. No `detector_id`, `alert_config_id`, stored-table or
  alert-decision change.

## What this session shipped (PRs #181–#192)

- **RFC 0001 phase 4a · `/api/v1`** (0.69.0). The hosted MCP reads as `GET` JSON, with the
  project in the path, plus `…/source` and `…/report`. One ISO contract, and the parity
  with the MCP tools is test-locked.
- **RFC 0001 phase 4b · the web on the platform, read side** (0.70.0). `dtk serve` serves
  the same `ui.js` bundle at `/ui/{project}` in a read-only platform mode, with a project
  switcher and `?window=`. `dtk ui` itself is unchanged.
- **RFC 0002 · anomaly correlation**, written, accepted, and phases 0–2 shipped:
  - **Phase 0** (benchmark, `benchmarks/correlation_audit.py`):
    - "merge whatever overlaps in time" falls from F1 0.91 at 13 metrics to precision
      0.18 at 43;
    - without lineage, 11–22 % of learned links are structural (false evidence);
    - lineage carries the cold start;
    - the "looks derived" lint is a net, not a guarantee.
  - **Phase 1** (0.71.0): `lineage: {measure, slice}` / `{ratio}` per metric. Project
    load refuses duplicates and two-spelling keys, `lineage: required` refuses a metric
    without the block, `dtk lineage [--json]` checks the whole project, and the 11th read
    tool `get_related_metrics` returns the family plus same-source-table metrics.
  - **Phase 2** (0.72.0 + 0.73.0): `list_anomaly_events` / `get_anomaly_event` (13 read
    tools) and `/api/v1/…/events`.
    - Episodes join along lineage / same-source edges only. Time overlap is listed as
      `also_anomalous`, never merged.
    - The headline is the family total, and each slice gets its share of the total's
      deviation.
    - An **Events** view (Metrics | Events) in `dtk ui` and the platform web.
- **Case C-003**: the first correlation probe on real production series.
  - Activity metrics co-break.
  - A minor slice is statistically indistinguishable from a real cross-measure link.
  - That is why lineage is declared, never inferred.

## How it was verified

- **Tests.** 1819 unit tests pass, and CI was green on every PR. `npm run check` passes,
  and the bundles are regenerated and CI-checked.
- **Live, headless Chromium:**
  - `/ui` and the Events view on `dtk serve` and `dtk ui`, on DuckDB demos (two projects;
    a total with slices, a shared source, an independent metric);
  - in both modes: expand, jump to a neighbour's event, filters, the detail overlay,
    390 px, no console errors.
- `dtk lineage` was run on a local copy of real production configs with lineage added to
  the slices: families printed and a planted duplicate refused.
- **Not verified on real state:** the events were never run on the production state
  (see the private STATE for why).

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| RFC 0002 phase 2 rest: a report line "part of event …", `correlation.scope_tags` | Next | `docs/rfcs/0002-anomaly-correlation.md` |
| RFC 0002 phase 1 rest: `lineage` in the `dtk ui` Builder; `dtk osi import` fills it | Small, any time | same RFC |
| RFC 0002 phase 3 · learned links (`dtk correlate`, `_dtk_metric_links`, the lint, `dtk lineage check`) | After phase 2 | same RFC |
| RFC 0002 phase 4 · alert grouping + slice inhibition (opt-in) | Last | same RFC |
| RFC 0001 4b·2 seamless refresh; 4c writes from the web; 4d tune under `/tune/…`; 4e browser identity | Queued | `docs/rfcs/0001-hosted-control-plane.md` |
| RFC 0003 phase 4 · make `--engine profile` the default | Waits for real use | `docs/rfcs/0003-autotune-v2-profiles.md` |
| Moving production state behind the gateway: **no state copy** — reprocess on PostgreSQL with `--steps load,detect`, switch the schedule when nothing is alerting | Waits on the author | private STATE |

## The next step

1. **Try the events on real data.** Run them against the production state, after the
   author declares `lineage` on the partition slices there. This is the first real check
   of phase 2.
2. Then pick one of:
   - the report line plus `scope_tags`, which finishes phase 2;
   - phase 3, learned links.

## Open issues

- #160 Per-alerting-block detector scoping (`alerting[].detectors`).
- #152 `dtk init` scaffolds an unrunnable example (no DuckDB option).
- #144 Trino as a source-only hybrid backend.
- #133 SQLite as a WAL state store.

## What the author needs to do

1. **Pin detectkit in production** (see the private STATE). The next image build would
   otherwise pull 0.73.0 by itself. That is safe, but upgrades should happen when you
   choose.
2. **Give real data for the events.** Grant access to the production state, or run
   `dtk ui` against it.
3. **Declare `lineage`** on the partition slices in the production configs. That is what
   the events need to group a total with its slices.
4. **For the gateway deployment:**
   - a bot account and a fine-grained PAT for the config repo;
   - a small PostgreSQL;
   - the MCP route;
   - a proxy in front of `/ui` that adds the bearer and the identity header.
5. **For automatic onboarding:** the generator must write `lineage` on every metric and
   gate on `dtk lineage` (or set `lineage: required`).

## What not to do

- **Nothing company-specific in this repo**, STATE included. Real names and the internal
  tracker go to `../detectkit-private/`; here only `Case C-NNN` plus a synthetic shape.
  `/close` runs the leak check.
- Don't merge anomaly episodes on time overlap alone. List them as `also_anomalous` (the
  correlation audit, DECISIONS 2026-12-01).
- Don't infer lineage statistically. It is declared, and the lint is only a net.
- Don't name new tools `*_incident*`: `get_incidents` already means `dtk tune` labels.
- Don't add a root `.dockerignore`. It silently strips the docs-site build context.
- Don't make `dtk mcp` / `dtk serve` writable by default, and don't tag before CI on
  `main` is green (`publish.yml` has no test gate).
- When killing a background server, don't use `pkill -f` / `pgrep -f | kill` with a
  pattern from the same command line: it kills the calling shell. Use a script file and
  its `$!`.
- Don't edit `website/src/content/docs/` (generated) or chase local `pre-commit` drift.

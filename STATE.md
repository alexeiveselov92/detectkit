# State — 3 December 2026 (second session)

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.74.0** on PyPI and as the image `ghcr.io/alexeiveselov92/detectkit:0.74.0`.
  The tag went on a green `main`, after green CI on PR #194.
- **RFC 0002 phase 2 is complete.** Everything is opt-in or read-only:
  - configs without `lineage` / `correlation:` behave as in 0.68.0;
  - no `detector_id`, `alert_config_id`, stored-table or alert-decision change.

## What this session shipped (PR #194, v0.74.0)

- **"Part of anomaly events" in the metric report** in `dtk ui`'s detail overlay and in
  `dtk serve` (`/api/v1/…/report` and the platform web).
  - One row per event in the window that the metric shared with another metric (a member
    or an `also_anomalous` neighbour) and where a member alerted.
  - Each row shows the metric's role ("slice of X · 40% of its deviation"), the
    deviation, the other members, and the unrelated neighbours. Clicking it zooms the
    chart.
  - `control.queries.metric_report_events` adds the optional `events` payload field.
  - `build_report_payload` stays project-free, so `dtk run --report` is unchanged.
- **`correlation.scope_tags`** in `detectkit_project.yml`.
  - A metric is in the scope of each listed tag it carries, else in one "rest" scope.
  - Same-source relations and the shared-dimension rule are judged per scope
    (`relations.scope_source_indexes`), and `also_anomalous` stays within a scope.
  - Declared lineage crosses scopes (DECISIONS 2026-12-03).
  - Unset: one scope, so every output is as before.
- Docs, the `init-claude` assets, the architecture rule, CLAUDE.md and the RFC are all in
  sync.
- Filed #195, a pre-existing bug: report x-axis labels overlap at 390 px after zooming in.

## How it was verified

- 1826 unit tests pass; ruff and black are clean. `npm run check` passes; the bundles
  were regenerated (only `report.js` changed) and CI checks them.
- Headless Chromium on a DuckDB demo at 1100 px and 390 px: the section renders, a click
  zooms the chart, no horizontal scroll, no console errors.
- PyPI reports 0.74.0, and the image workflow succeeded.
- **Not verified on real state:** events (and now the report line) have never run on the
  production state (see the private STATE).

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| Events on real data (prod state + `lineage` on the slices) | Waits on the author | private STATE |
| RFC 0002 phase 1 rest: `lineage` in the `dtk ui` Builder; `dtk osi import` fills it | Small, any time | `docs/rfcs/0002-anomaly-correlation.md` |
| RFC 0002 phase 3 · learned links (`dtk correlate`, `_dtk_metric_links`, the lint, `dtk lineage check`) | Next big piece | same RFC |
| RFC 0002 phase 4 · alert grouping + slice inhibition (opt-in) | Last | same RFC |
| RFC 0001 4b·2 seamless refresh; 4c writes from the web; 4d tune under `/tune/…`; 4e browser identity | Queued | `docs/rfcs/0001-hosted-control-plane.md` |
| RFC 0003 phase 4 · make `--engine profile` the default | Waits for real use | `docs/rfcs/0003-autotune-v2-profiles.md` |
| **Context split** (author asked 2026-12-08): `.claude/rules/architecture.md` is 146 KB and CLAUDE.md 30 KB, all loaded every session. Split as abkit did — see "Context split" below | Next small piece, one PR | ab-analysis-kit PR #135 |
| Moving production state behind the gateway: **no state copy**. Reprocess on PostgreSQL with `--steps load,detect`, and switch the schedule when nothing is alerting. | Waits on the author | private STATE |

## The next step

1. **Try the events on real data**, once the prod-state MCP is authorized or the author runs
   `dtk ui` on the prod state with `lineage` declared. This is the first real check of
   phase 2, report line included.
2. Then pick one:
   - **phase 3** (learned links). Write its design delta into the RFC first: the
     `_dtk_metric_links` table, `dtk correlate`, and the lint threshold from phase 0
     (0.88 share flagged, ≤ 0.6 not);
   - the small phase 1 rest (the Builder `lineage` section, OSI import);
   - #195 as a quick fix.

## Context split (queued, the author asked; do not re-ask)

Copy ab-analysis-kit PR #135 (`alexeiveselov92/ab-analysis-kit`, squash f6c987d): its
always-loaded context went from ~230 KB to ~39 KB with 0 lines lost.

- Keep `architecture.md` as the always-loaded core (shape, package map, invariants,
  cross-cutting contracts) plus a routing table "which area file holds what".
- Move the per-milestone/per-area "facts" blocks VERBATIM into `.claude/rules/areas/*.md`,
  each with `paths:` YAML frontmatter (globs from the repo root); Claude Code loads such a
  file on the first Read/Write/Edit of a matching path. The core tells a session to read
  the area file itself when no matching file has been opened yet.
- Each file < 40 000 characters (`wc -m`): past that only its start loads.
- Move CLAUDE.md's long "Done — …" narrative into an area file (`paths:` on ROADMAP,
  CHANGELOG, RFCs); keep CLAUDE.md's status to a few bullets.
- Script-check that every non-empty line of the old file survives somewhere.
- Update the skills that point at architecture.md (where a WP writes its facts: the area
  file, never the core) and `website/scripts/sync-docs.mjs` (strip the frontmatter; one
  page per area file; a sidebar entry each).

## Open issues

- #195 Report chart: x-axis labels overlap at phone width after zooming in.
- #160 Per-alerting-block detector scoping (`alerting[].detectors`).
- #152 `dtk init` scaffolds an unrunnable example (no DuckDB option).
- #144 Trino as a source-only hybrid backend.
- #133 SQLite as a WAL state store.

## What the author needs to do

1. **Pin detectkit in production** (see the private STATE). The next image build will
   otherwise pull 0.74.0 by itself. That is safe, but upgrade when you choose.
2. **Authorize the prod-state MCP** (named in the private STATE) in Claude Code (`/mcp`), or run `dtk ui` against
   the prod state. Real-data checks need one of the two.
3. **Declare `lineage`** on the partition slices in the production configs. Events need
   it to group a total with its slices.
4. **For the gateway deployment:**
   - a bot account and a fine-grained PAT for the config repo;
   - a small PostgreSQL;
   - the MCP route;
   - a proxy in front of `/ui` that adds the bearer and the identity header.
5. **For automatic onboarding:** the generator must write `lineage` on every metric and
   gate on `dtk lineage` (or set `lineage: required`). If one project holds several
   products, also tag each metric with its product and list those tags in
   `correlation.scope_tags`.

## What not to do

- **Nothing company-specific in this repo**, STATE included. Real names and the internal
  tracker go to `../detectkit-private/`; here only `Case C-NNN` plus a synthetic shape.
  `/close` runs the leak check.
- Don't merge anomaly episodes on time overlap alone. List them as `also_anomalous` (the
  correlation audit, DECISIONS 2026-12-01).
- Don't infer lineage statistically. It is declared, and the lint is only a net. Scopes
  never cut a declared lineage edge.
- Don't compute events inside `build_report_payload`: it must stay project-free for
  `dtk run --report`.
- Don't name new tools `*_incident*`: `get_incidents` already means `dtk tune` labels.
- Don't add a root `.dockerignore`. It silently strips the docs-site build context.
- Don't make `dtk mcp` / `dtk serve` writable by default, and don't tag before CI on
  `main` is green (`publish.yml` has no test gate).
- When killing a background server, don't use `pkill -f` / `pgrep -f | kill` with a
  pattern from the same command line: it kills the calling shell. Use a script file and
  its `$!`.
- Don't edit `website/src/content/docs/` (generated) or chase local `pre-commit` drift.

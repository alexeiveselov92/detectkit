# State — 9 December 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.77.0** on PyPI and as the image `ghcr.io/alexeiveselov92/detectkit:0.77.0`.
  Each tag went on a green `main`.
- **RFC 0002 phases 3 and 4a are shipped.** Everything is opt-in or read-only: configs
  without `lineage` / `correlation:` behave as in 0.68.0; no `detector_id`,
  `alert_config_id`, stored-table or alert-decision change.
- **The contributor context is split** (this PR): the always-loaded context dropped from
  ~193 KB to ~48 KB.

## What shipped since the last STATE (v0.75.0 – v0.77.0)

- **v0.75.0 · `dtk correlate`** — learned co-anomaly links into `_dtk_metric_links`
  (circular-shift null, ≥ 5 episodes, p < 0.01, lift ≥ 2; never inside a lineage family or
  across scopes). `get_related_metrics.learned`; they join events only under
  `correlation.learned_links: true`.
- **v0.76.0 · `dtk lineage check`** — the read-only "looks derived" lint over stored series
  (`contained` / `moves_together`); `correlation.independent` silences a pair; exit 1 on a
  flag.
- **v0.77.0 · alert grouping (phase 4a)** — `correlation.alert_grouping` folds the alerts of
  one lineage family firing in the same `dtk run` into one message per channel, led by the
  total, with an "Also alerting" / "Also recovered" section on every channel. State is
  stamped at the end-of-run flush, only for delivered members. Metric-level
  `alert_grouping: false` opts out. `--json` gains `alerts_folded` / `alert_groups`.
- **Context split** (ab-analysis-kit PR #135 copied):
  - `.claude/rules/architecture.md` is the core (shape, pipeline, module map, idempotency,
    design decisions) plus a routing table and "Cross-cutting contracts".
  - The per-subsystem sections moved verbatim into `.claude/rules/areas/` (database,
    detection, alerting, tuning, ui, platform, lineage), each with `paths:` frontmatter.
  - CLAUDE.md's per-feature Quick reference moved to `areas/features.md`.
  - `/start` and `/close` point at the area files; the site renders each as a sub-page of
    Architecture.

## How it was verified

- v0.77.0: 65 new unit tests (plan, buffer, every channel, end-to-end DuckDB `dtk run`,
  grouping-on-without-lineage byte-identity). A smoke run sent 2 posts grouped vs 4
  ungrouped. PyPI and the image workflow confirmed 0.77.0.
- Context split: every non-empty line of the old `architecture.md` and `CLAUDE.md` is
  present in the core, CLAUDE.md or an area file (scripted, 0 missing); every rules file is
  under 40 000 characters; `sync-docs` runs with no link warnings and the site builds.
- **Not verified on real state:** events, learned links, the lint and grouped messages have
  never run on the production state or in a real Slack / Mattermost (see the private STATE).

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| RFC 0002 phase 4b · incident state across runs (`_dtk_incident_state`, follow-ups, one recovery per incident, `max_open` expiry, per-family lock) | Next big piece | `docs/rfcs/0002-anomaly-correlation.md` |
| RFC 0002 phase 4c · optional reads of incident state | After 4b | same RFC |
| RFC 0002 phase 1 rest: `lineage` in the `dtk ui` Builder; `dtk osi import` fills it | Small, any time | same RFC |
| Real-data check: events, links, lint, grouping on prod state | Waits on the author | private STATE |
| RFC 0001 4b·2 seamless refresh; 4c writes from the web; 4d tune under `/tune/…`; 4e browser identity | Queued | `docs/rfcs/0001-hosted-control-plane.md` |
| RFC 0003 phase 4 · make `--engine profile` the default | Waits for real use | `docs/rfcs/0003-autotune-v2-profiles.md` |
| Moving production state behind the gateway: **no state copy**. Reprocess on PostgreSQL with `--steps load,detect`, and switch the schedule when nothing is alerting. | Waits on the author | private STATE |

## The next step

1. **Fix #200** (cooldown resets when a run sees no fresh detections). It is pre-existing,
   reproduces with grouping off, and 4b's incident state would inherit it.
2. Then **phase 4b**: write its design delta into the RFC first (the table, the lock
   key `incident:<family>`, how `dtk clean` prunes it).
3. Small pieces any time: the phase 1 rest, #195.

## Open issues

- #200 Cooldown is reset (and the alert repeats) when a run sees no fresh detections.
- #195 Report chart: x-axis labels overlap at phone width after zooming in.
- #160 Per-alerting-block detector scoping (`alerting[].detectors`).
- #152 `dtk init` scaffolds an unrunnable example (no DuckDB option).
- #144 Trino as a source-only hybrid backend.
- #133 SQLite as a WAL state store.

## What the author needs to do

1. **Pin detectkit in production** (see the private STATE). The next image build will
   otherwise pull 0.77.0 by itself. That is safe (all new behavior is opt-in), but upgrade
   when you choose.
2. **Try a grouped message in a real Slack / Mattermost**: set
   `correlation.alert_grouping: {}` on a project whose total and slices declare `lineage`.
3. **Authorize the prod-state MCP** (named in the private STATE) in Claude Code (`/mcp`),
   or run `dtk ui` against the prod state. Real-data checks need one of the two.
4. **Declare `lineage`** on the partition slices in the production configs. Events,
   links and grouping need it.
5. **For the gateway deployment:**
   - a bot account and a fine-grained PAT for the config repo;
   - a small PostgreSQL;
   - the MCP route;
   - a proxy in front of `/ui` that adds the bearer and the identity header.
6. **For automatic onboarding:** the generator must write `lineage` on every metric and
   gate on `dtk lineage check` (or set `lineage: required`). If one project holds several
   products, also tag each metric with its product and list those tags in
   `correlation.scope_tags`.

## What not to do

- **Nothing company-specific in this repo**, STATE included. Real names and the internal
  tracker go to `../detectkit-private/`; here only `Case C-NNN` plus a synthetic shape.
  `/close` runs the leak check.
- **Don't grow the core `architecture.md`.** A subsystem's facts go into its
  `.claude/rules/areas/` file; each rules file stays under 40 000 characters (`wc -m`).
  A new area file needs `paths:`, a routing-table row, and a `sync-docs.mjs` + sidebar
  entry.
- Don't merge anomaly episodes on time overlap alone. List them as `also_anomalous` (the
  correlation audit, DECISIONS 2026-12-01).
- Don't infer lineage statistically. It is declared, and the lint is only a net. Scopes
  never cut a declared lineage edge.
- Don't group no-data or error alerts, and don't wait across runs to group (4a decision,
  DECISIONS 2026-12-03).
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

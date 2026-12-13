# State — 13 December 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.101.2** on PyPI (2026-12-13) and as the image
  `ghcr.io/alexeiveselov92/detectkit:0.101.2`. Every tag went on a green `main`
  (merge → main CI green → tag → publish → PyPI).
- **Every RFC is shipped:** RFC 0001 through phase 4 (phase 5, own runs, deferred), RFC 0002,
  RFC 0003, RFC 0004 (web redesign, v0.95.0–v0.99.0), RFC 0005 (agent knowledge over MCP,
  v0.98.0 → `dtk init-claude` removed in v0.100.0). No RFC is open.
- Everything since 0.68.0 is opt-in or read-only. No `detector_id` and no existing
  `alert_config_id` changed.
- **A real `dtk serve` deployment is prepared** in a company config repository and handed
  to DevOps (details private). It is read-only, behind the company MCP gateway and an SSO
  proxy, over the existing `_dtk_*` state.

## What shipped recently (v0.99.0 – v0.101.2)

- **v0.99.0 · the metric page and the incident page** (#232, RFC 0004 2c + 3 + 4).
- **Docs: "Connect your AI agent"** (#233, RFC 0005 phase 2): the page, the README and the
  landing's terminal point at `dtk mcp`.
- **v0.100.0 · `dtk init-claude` removed** (#234, RFC 0005 phase 3): a hidden stub prints
  the `dtk mcp` pointer, exits 2, writes nothing.
- **v0.101.0 · faster `autoreg` and clamp** (#235): batched `autoreg`, point-by-point
  stepping after a clamp flag; bit-identical; `search` autotune 30.3 s → 20.2 s.
- **v0.101.1 · a server heals after a cold start** (#236): a `dtk serve` / `dtk mcp` handle
  opened before its `_dtk_*` tables were readable used to answer "no data yet" until a
  restart. `ProjectHandle.refresh_ready()` re-probes on use (throttled to 10 s; `reopen`
  rebuilds a missing manager), the overview warm-up probes each tick, `/health` reports
  `tables_ready` per project (cached, still 200). Found while preparing the deployment.
- **Site: a fresh look** (#238, merged; the cockpit part released in v0.101.2): honest "installs/mo" (downloads with a reported OS,
  ~1 in 9 of raw), readable badge names, the `dtk ui` mock on today's overview, a
  playground that fits a phone and follows the light theme, cockpit mode buttons on one row
  below 520 px (`tune.js` / `ui.js`), plain-text doc titles, "Top of page" in the table
  of contents.
- **v0.101.2 · the cockpit fits a phone** (the #238 bundles) and a steady `/api/v1`
  parity test: it froze no clock, so a health reason rounded to 0.1 h ("newest point is
  N h behind") differed when the route and its query straddled a 6-minute tick. The
  test now stops `now_utc_naive` for every `detectkit` module and compares exactly.

## How it was verified

- **v0.99.0:** 2255 unit tests, parity checks, bundles rebuilt, 14 headless screenshots.
- **v0.100.0:** 2250 unit tests; the stub exits 2 and creates nothing.
- **v0.101.0:** 2301 unit tests; 132 configs byte-equal to v0.100.0's output.
- **v0.101.1:** 2307 unit tests, including an end-to-end `dtk serve` that starts before
  its DuckDB state exists, answers "no data yet", then data, with no restart. Also
  `dtk serve` 0.101.1 on a real production state (read-only user): `tables_ready: true`
  in `/health`; with a wrong user `false` (still 200). Main CI green before each tag.
- **Not verified on real state:** events, learned links, the lint, grouping, incidents,
  detector scope and the metric/incident pages never ran on production state or in a real
  Slack / Mattermost. The heal itself (false → true) ran in tests, not against prod.

## Known risks of bulk onboarding (deferred until real experience)

The author's call (2026-12-13): onboard real metrics first, fix what actually breaks.
`profile` autotune scored F1 0.91 on the synthetic product set but was co-written with
it; real evidence is 8 similar metrics (Case C-002). Where bulk onboarding may fail:

1. **Holidays and one-off days** alert on every metric at once (RFC 0003 open question 3).
   Stopgap: `suppress_until` around the date.
2. **Short history** (< 14 days): no seasonal keys, `autoreg` only.
3. **Sparse / near-zero / constant counts:** weak keys lost in noise (4 of 30 misses);
   constant and mostly-zero series not tested.
4. **A permanent level shift** alerts until the one-week level catches up; the trend test
   misses an off-center shift.
5. **Direction** is not inferred: both ways by default.
6. **Alert volume** is budgeted per metric (≈ 0.5 excess/week): hundreds of metrics →
   hundreds a week in one channel unless `lineage` groups them (open question 4).
7. **Run time:** metrics run serially; a clamp metric's scheduled run is ≈ 1.3 s, so a few
   hundred metrics outgrow a 10-minute interval (`--threads` is the fix).
8. **Tuning is one-shot:** `dtk autotune` writes `__tuned_*.yml` for a human to adopt;
   nothing re-tunes a metric whose shape drifted.

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| The `dtk serve` deployment behind the company gateway | With DevOps | private STATE |
| Real-data check: events, links, lint, grouping, the new pages on prod state | Waits on the deployment | private STATE |
| Bulk onboarding risks (above) | Deferred until real metrics show them | this file |

## The next step

1. **Wait for real use.** When metrics are onboarded in bulk, measure against the risk
   list above and fix what breaks, starting from the real failures.
2. **Candidates when needed:** `--threads` (once a run nears its interval); holidays in the
   baseline; a project/channel-level alert budget; a scheduled clamp run reading its clamp
   history from `_dtk_detections` (changes incremental flags: needs a decision); lean
   autotune results; Prophet/TimesFM (RFC).

## Open issues

None open.

## What the author needs to do

1. **Follow the DevOps ticket** (private STATE). When it is done, check `/health`
   (`tables_ready: true`), open the site, and ask your agent a question through the gateway.
2. **Upgrading production later** is one pull request in the config repo: bump the pin
   and the server image's base (version + digest) together; CI refuses a mismatch.
3. **Connect your agent with `dtk mcp`** and delete the old `init-claude` files
   (`.claude/rules/detectkit/`, `.claude/skills/dtk-*`, the managed `CLAUDE.md` block).
4. **Declare `lineage`** on the partition slices in prod (grouping and families need it).
5. **Around New Year,** suppress alerts on holiday-sensitive metrics (`suppress_until`).

## What not to do

- **Nothing company-specific in this repo**, STATE included. Real names and the internal
  tracker go to `../detectkit-private/`; here only `Case C-NNN` plus a synthetic shape.
  `/close` runs the leak check.
- **Don't grow the core `architecture.md`.** A subsystem's facts go into its
  `.claude/rules/areas/` file; each rules file stays under 40 000 characters (`wc -m`).
- Don't do work for another repository in this session: start a session there.
- Don't paste guide text into users' repos again (no `AGENTS.md` writer, no per-client
  installers): the guides are served live by `dtk mcp`.
- Don't merge anomaly episodes on time overlap alone, infer lineage statistically, or
  group no-data / error alerts.
- Don't compute events inside `build_report_payload`: it must stay project-free for
  `dtk run --report`.
- Don't name new tools `*_incident*`: `get_incidents` already means `dtk tune` labels.
- Don't filter detector scope in the SQL fetch (`_OrchestratorBase._scoped` is the seam).
- Don't add a root `.dockerignore`. It silently strips the docs-site build context.
- Don't make `dtk mcp` / `dtk serve` writable by default, and don't tag before CI on
  `main` is green (`publish.yml` has no test gate).
- Don't make `/health` fail on `tables_ready: false`: a project without state yet is a
  working server, and probes would then kill it.
- When killing a background server, don't use `pkill -f` with a pattern from the same
  command line; kill by PID. Port 8765 on this machine is taken by something else.
- Don't release over a dirty tree; release by SHA on `origin/main`.
- Don't edit `website/src/content/docs/` (generated) or chase local `pre-commit` drift.

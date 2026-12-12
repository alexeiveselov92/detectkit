# State — 12 December 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.101.0** on PyPI (2026-12-12) and as the image
  `ghcr.io/alexeiveselov92/detectkit:0.101.0`. **v0.101.1** (a server that started
  before its state was readable heals without a restart) is on
  `fix/serve-reprobe-tables`. Each tag went on a green `main`
  (merge → main CI green → tag → publish → PyPI).
- **RFC 0004 (web redesign) is fully shipped** (v0.95.0–v0.99.0). **RFC 0001** is shipped
  through phase 4 (phase 5, own runs, deferred). **RFC 0002** and **RFC 0003** are shipped.
- **RFC 0005 (agent knowledge over MCP) is fully shipped:** phase 1 in v0.98.0, phase 2
  (docs and the site, #233) on 2026-12-12, phase 3 (`dtk init-claude` removed) in v0.100.0.
- Everything since 0.68.0 is opt-in or read-only. No `detector_id` and no existing
  `alert_config_id` changed.

## What shipped recently (v0.95.0 – v0.101.0)

- **v0.95.0 · light and dark themes** (#226, RFC 0004 phase 1): one token file
  (`website/src/styles/tokens.css`) for `dtk ui`, `dtk tune`, reports and their
  `dtk serve` twins; Auto / Light / Dark toggle.
- **v0.96.0 · four places** (RFC 0004 2a): Overview · Incidents · Relations · Activity.
- **v0.97.0 · one time range control** (RFC 0004 2b): any window on every read
  (`?from=&to=`; MCP/API take `<from>..<to>` ranges).
- **v0.98.0 · the guides over MCP** (RFC 0005 phase 1): `list_guides` / `get_guide` /
  `search_guides` / `validate_metric`, resources + workflow prompts, project-less start,
  `--print-config`; `dtk init-claude` deprecated (renders the same files).
- **v0.99.0 · the metric page and the incident page** (RFC 0004 2c + 3 + 4): Chart · Tune ·
  Settings · Incidents · History tabs in the page; the incident page with the deviation
  chart and "Add to the family"; the "Watched by" describer; phone dock + PWA manifest;
  `/tune/{p}/{m}` on `dtk serve` 307s to the metric page's Tune tab.

- **v0.100.0 · `dtk init-claude` removed** (RFC 0005 phase 3): a hidden stub prints the
  `dtk mcp` pointer and the files safe to delete, exits 2, writes nothing.
- **v0.101.0 · faster `autoreg` and clamp** (#235): batched `autoreg`, point-by-point
  stepping after a clamp flag; bit-identical; `search` autotune 30.3 s → 20.2 s.

## This session

- Shipped v0.99.0 (PR #232).
- RFC 0005 phase 2 merged (#233): the "Connect your AI agent" page
  (`docs/getting-started/ai-agents.md`); the docs and README point at it; the landing's
  terminal shows connecting an agent (topic rows test-locked in `test_agent_guides.py`).
  The site deployed on merge.
- RFC 0005 phase 3 → v0.100.0: renderer, packaged `CLAUDE.md` section and their tests
  deleted; `INIT_CLAUDE_REMOVED` stub in `cli/main.py`; docs and rules say "removed".
- Shipped v0.101.0 (#235): batched `autoreg` (`_autoreg_fast.py`) and point-by-point
  stepping after a clamp. Numbers in `benchmarks/README.md` ("Detection speed, part 2").
- v0.101.1 (`fix/serve-reprobe-tables`), found while preparing a real `dtk serve`
  deployment: a handle opened before its `_dtk_*` tables were readable answered "no
  data yet" until a restart while `/health` stayed green. `ProjectHandle.refresh_ready()`
  now re-probes on use (throttled to 10 s, `reopen` rebuilds a missing manager), the
  overview warm-up probes each tick, and `/health` reports `tables_ready` per project.

## How it was verified

- **v0.99.0:** 2255 unit tests, ruff/black clean, parity checks, bundles rebuilt, leak
  check clean; 14 headless-Chromium screenshots (light/dark/phone) of a synthetic DuckDB
  demo; main CI green before the tag; 0.99.0 on PyPI.
- **Docs PR:** the site builds (59 pages), every link on the new page resolves, headless
  screenshots of the page and the landing block (desktop + phone, no console errors).
- **v0.100.0:** 2250 unit tests, ruff/black clean; the stub exits 2 and creates nothing.
- **v0.101.0:** 2301 unit tests (parity: dense clamp flags, 30 autoreg configs, edge
  series, a singular block); 132 configs byte-equal to v0.100.0's output; the same
  autotune winner and score; main CI green before the tag; 0.101.0 on PyPI.
- **v0.101.1:** 2307 unit tests, including a `dtk serve` end-to-end test that starts
  before its DuckDB state exists, answers "no data yet", then data, with no restart.
- **Not verified on real state:** events, learned links, the lint, grouping, incidents,
  detector scope and the new metric/incident pages never ran on production state or in a
  real Slack / Mattermost. "Add to the family" was checked by tests only.

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| Real-data check: events, links, lint, grouping, scope, the new pages on prod state | Waits on the author | private STATE |
| A real `dtk serve` deployment behind the company gateway | Handed to DevOps (prepared in the config repo) | private STATE |
| Moving production state behind the gateway (no state copy; reprocess with `--steps load,detect`) | Waits on the author | private STATE |

## The next step

1. **Candidates, by value:** a clamp scheduled run reads its clamp history from
   `_dtk_detections` instead of re-scoring ~18k context points (changes incremental
   flags to the continuous ones: needs a decision); `--threads`; lean autotune
   results; Prophet/TimesFM (RFC).
2. Optional: harden the flaky clock comparison in `test_serve_api`.

## Open issues

None open.

## What the author needs to do

1. **Pin detectkit in production** (see the private STATE); upgrade when you choose — all
   new behavior is opt-in.
2. **Connect your agent with `dtk mcp`** and delete the old `init-claude` files
   (`.claude/rules/detectkit/`, `.claude/skills/dtk-*`, the managed `CLAUDE.md` block).
3. **Declare `lineage`** on the partition slices in prod (grouping and families need it).
4. **Try grouping in a real Slack / Mattermost:** `correlation.alert_grouping: {}`, run twice.
5. **On the gateway deployment:** `dtk serve --overview-refresh 30`, `web_url: ${DTK_WEB_URL}`
   on the scheduler (alert links open the metric page), a bot PAT for the config repo, a
   small PostgreSQL, the MCP route, a proxy in front of `/ui` adding the bearer + identity.

## What not to do

- **Nothing company-specific in this repo**, STATE included. Real names and the internal
  tracker go to `../detectkit-private/`; here only `Case C-NNN` plus a synthetic shape.
  `/close` runs the leak check.
- **Don't grow the core `architecture.md`.** A subsystem's facts go into its
  `.claude/rules/areas/` file; each rules file stays under 40 000 characters (`wc -m`).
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
- When killing a background server, don't use `pkill -f` with a pattern from the same
  command line; kill by PID. Port 8765 on this machine is taken by something else.
- Don't release over a dirty tree; release by SHA on `origin/main`.
- Don't edit `website/src/content/docs/` (generated) or chase local `pre-commit` drift.

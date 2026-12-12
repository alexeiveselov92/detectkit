# State — 12 December 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.99.0** on PyPI (2026-12-11) and as the image
  `ghcr.io/alexeiveselov92/detectkit:0.99.0`. Each tag went on a green `main`
  (merge → main CI green → tag → publish → PyPI).
- **RFC 0004 (web redesign) is fully shipped** (v0.95.0–v0.99.0). **RFC 0001** is shipped
  through phase 4 (phase 5, own runs, deferred). **RFC 0002** and **RFC 0003** are shipped.
- **RFC 0005 (agent knowledge over MCP):** phase 1 shipped in v0.98.0; phase 2 (docs and
  the site) is on `docs/agent-over-mcp`; phase 3 (remove `dtk init-claude`) is left.
- Everything since 0.68.0 is opt-in or read-only. No `detector_id` and no existing
  `alert_config_id` changed.

## What shipped recently (v0.95.0 – v0.99.0)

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

## This session

- Shipped v0.99.0 (PR #232).
- RFC 0005 phase 2 (branch `docs/agent-over-mcp`): the "Connect your AI agent" page
  (`docs/getting-started/ai-agents.md`, registered in `sync-docs.mjs` + the sidebar);
  the quickstart, installation, overview, autotuning, CLI reference, MCP guide and README
  point at it instead of `dtk init-claude`; the landing's `init-claude` terminal became a
  "connect your agent" one, with its topic rows test-locked in `test_agent_guides.py`;
  the release checklist's third surface is the agent guides. Docs only: the site deploys
  on merge to `main`, nothing in the wheel changed, so no version bump.

## How it was verified

- **v0.99.0:** 2255 unit tests, ruff/black clean, parity checks, bundles rebuilt, leak
  check clean; 14 headless-Chromium screenshots (light/dark/phone) of a synthetic DuckDB
  demo; main CI green before the tag; 0.99.0 on PyPI.
- **Docs PR:** the site builds (59 pages), every link on the new page resolves, headless
  screenshots of the page and the landing block (desktop + phone, no console errors).
- **Not verified on real state:** events, learned links, the lint, grouping, incidents,
  detector scope and the new metric/incident pages never ran on production state or in a
  real Slack / Mattermost. "Add to the family" was checked by tests only.

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| RFC 0005 phase 3: remove `dtk init-claude` (exit 2 + notice) one or two releases after 0.98 | Next, after the docs PR | `docs/rfcs/0005-agent-knowledge-over-mcp.md` |
| Real-data check: events, links, lint, grouping, scope, the new pages on prod state | Waits on the author | private STATE |
| A real `dtk serve` deployment behind a proxy | Waits on the author | `docs/guides/hosted-platform.md` |
| Moving production state behind the gateway (no state copy; reprocess with `--steps load,detect`) | Waits on the author | private STATE |

## The next step

1. **Merge the docs PR** (site deploys on merge).
2. **Candidates, by value:** RFC 0005 phase 3; `autoreg`'s per-point refit + lean autotune
   results (detection speed); `--threads`; Prophet/TimesFM (RFC).
3. Optional: harden the flaky clock comparison in `test_serve_api`.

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

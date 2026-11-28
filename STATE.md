# State — 28 November 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released:** v0.67.2 on PyPI (`enabled: false` honored, #162). `main` is green.
- detectkit runs in production at the maintainer's company. Treat `main` as prod:
  that project runs an editable install of this repo, so a merge reaches it on its next
  restart, before any PyPI release.
- **No feature is in flight.** This session set up the context flow:
  - `/start` and `/close`, this file, `docs/context/DECISIONS.md` and `docs/rfcs/`;
  - the private sibling repo `detectkit-private` for real cases, with a leak check.

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| **Anomaly correlation and clustering**: group related metric anomalies into one incident, like commercial monitoring tools | Idea, no RFC yet | `docs/rfcs/` (next) |
| **MCP as a control plane**: a `dtk mcp` an agent can drive the whole project through, placed behind an MCP gateway | Idea, no RFC yet | `docs/rfcs/` (after clustering) |
| DB wave 2: Trino (#144), then decide Databricks | Paused | issue #144 |
| Distribution: GoatCounter, MCP registry, awesome-lists, EN article, Show HN | Paused | DECISIONS 2026-07-13 |

## Open issues

- #160 Per-alerting-block detector scoping (`alerting[].detectors`).
- #152 `dtk init` scaffolds an unrunnable example (no DuckDB option).
- #144 Trino as a source-only hybrid backend.
- #133 SQLite as a WAL state store.

## The next step

1. **RFC 0001: anomaly correlation and clustering.** Sections:
   - problem;
   - how commercial tools do it: Datadog Watchdog / event correlation, Dynatrace Davis,
     BigPanda, PagerDuty AIOps, Grafana;
   - candidate signals: co-occurrence in time, a shared tag/folder/upstream, series
     correlation;
   - where it lives in the pipeline: a post-alert step over `_dtk_detections`;
   - how a cluster renders in alerts, `dtk ui` and MCP;
   - opt-in and default-off;
   - phases.

   Real cases from the author go to `detectkit-private/cases/`. The RFC cites them only
   as `Case C-NNN` with synthetic shapes.
2. **RFC 0002: MCP control plane.** The current server is read-only by enforced design
   (DECISIONS 2026-07-12), so this RFC reverses it. Needs:
   - write tools behind an explicit opt-in, with read-only staying the default;
   - an HTTP transport for a gateway;
   - auth and scope;
   - which processes the server may drive: run, autotune, clean, metric CRUD.

## What the author needs to do

1. Bring 2–3 real cases where several metrics broke at once and alerts came scattered:
   which metrics, when, and what you wanted to receive instead. I file them privately.
2. Describe the company MCP gateway's requirements (transport, auth, how a server is
   registered). This also goes to the private repo only.
3. When convenient, run the never-run MotherDuck smoke once with your free token:
   `MOTHERDUCK_TOKEN=... pytest tests/integration/test_motherduck.py`.

## What not to do

- **Nothing company-specific in this repo.** No real metric, project or host names, and
  no data dumps: real cases go to `../detectkit-private/cases/`, and here only
  `Case C-NNN` plus a synthetic shape. `/close` runs the leak check.
- Don't start building a big feature before its RFC is agreed with the author.
- Don't tag a release before CI on `main` is green: `publish.yml` has no test gate.
- Don't make `dtk mcp` writable by default. Read-only stays the default even after
  RFC 0002.
- Don't edit `website/src/content/docs/` (generated) or trust local `pre-commit`
  version-drift noise (`CLAUDE.md`, "Dev gotchas").

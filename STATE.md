# State — 10 December 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.92.0** on PyPI and as the image `ghcr.io/alexeiveselov92/detectkit:0.92.0`.
  Each tag went on a green `main` (scripted: merge → main CI green → tag → publish → PyPI).
- **RFC 0002 (anomaly correlation) is fully shipped**: lineage, events, learned links,
  the lint, and alert grouping within a run, across runs, and its reads.
- Everything since 0.68.0 is opt-in or read-only. Configs that don't use the new
  fields behave as before. No `detector_id` changed, and no existing `alert_config_id`
  changed.

## What shipped this session (v0.77.1 – v0.92.0)

- **v0.77.1 · #200.** A run that sees no fresh detection since the last alert is no
  longer a recovery. Before, it reset the cooldown and re-alerted, or sent a false
  all-clear. The replay mirrors this.
- **v0.78.0 / v0.79.0 · RFC 0002 4b / 4c.** Incidents across runs
  (`_dtk_incident_state`, follow-ups, one recovery per incident, `max_open` expiry) and
  their reads `list_alert_groups` / `get_alert_group` (MCP + `/api/v1`, events marked).
- **v0.80.0 · lineage in the Builder and `dtk osi import --slice`, plus #195** (report
  x-axis labels at dpr > 1 and phone width).
- **v0.81.0 · #152.** `dtk init --db-type duckdb` scaffolds a runnable project with a
  self-contained demo metric. It also fixes a DuckDB bug: a state file named like the
  schema (`detectkit.duckdb`) raised a catalog/schema ambiguity error, and tables are
  now fully qualified.
- **v0.82.0 · #160.** `alerting[].detectors` (types or 0-based positions) scopes a
  block's quorum, so a band can page the team and a floor can page on-call. Bad entries
  are refused at load. The scope applies to live alerts, recovery, the report, the UI
  and events.
- **v0.83.0 · RFC 0001 4b·2.** Opt-in `--overview-refresh N`: a server-side status
  cache; `/ui` reads the whole table once, then only changed rows (`…/overview?since=`).
- **v0.84.0 · RFC 0001 4c·1.** With `--enable-writes`, every MCP write tool is also a
  `POST` under `/api/v1` (same roles, tokens, audit; `via=api`; CSRF guard).
- **v0.85.0 · RFC 0001 4c·2a.** The platform `/ui` acts by role (`--enable-writes`):
  - run and jobs for editors (the alert step from operator), Unlock for operators;
  - Clean stale for admins, preview → confirm;
  - all through the 4c·1 routes. The badge shows the role.
- **v0.86.0 · RFC 0002 phase 5.** The web's **Groups** and **Families** views (alert
  groups; families, shared tables, learned links, looks-derived pairs) and a **Related**
  strip in the detail, local and platform. Read: `…/relations`.
- **v0.87.0 · alert → web link.** Project `web_url` (`${DTK_WEB_URL}`): set ⇒ every
  alert links "Open in detectkit" to `/ui/<p>?metric=<m>`; unset ⇒ no link, unchanged.
- **v0.87.1 · flat series aren't slices.** First real-data run of the Families view:
  8 false looks-derived pairs (flat counts), now 0 (Case C-004).
- **v0.88.0 · the platform page edits configs** (RFC 0001 4c·2b): the editor saves as a
  proposal (PR or in place), admin Delete, `stop_job`, an Audit tab.
- **v0.89.0 · the tune cockpit on the platform** (4d): `/tune/{p}/{m}`; Apply and Save
  incidents go through the config store, Run autotune is a polled job.
- **v0.90.0 · browser sign-in** (4e): a sign-in proxy's signed assertion (JWKS +
  audience) replaces the bearer for browsers; a bad one is a 401.
- **v0.91.0 · Trino** (#144): the third source-only hybrid backend (`type: trino`).
- **v0.92.0 · SQLite state** (#133): `type: sqlite`, WAL, one `main` database; `dtk ui`
  + a spawned `dtk run` share one local file (DuckDB can't).

## How it was verified

- **Full unit suite:** 1995 passed, 3 skipped. ruff and black are clean, and the leak
  check is clean. Each release's CI was green before its tag.
- **End-to-end DuckDB `dtk run` tests:** #200 (two runs, no new point), 4b (follow-up,
  incident recovery), #152 (init demo: 3 anomalies, 2 alerts), #160 (two blocks, only
  the scoped channel posts).
- **4b·2:** 9 unit tests (warm-up, deltas, aging, errors, idle windows, the route).
  A live `dtk serve --overview-refresh 2` on the DuckDB demo was checked in headless
  Chromium: one `/overview` read, then only `?since=` polls; no per-metric `/status`.
- **4c·1:** 11 tests through the ASGI app (roles, audit `via=api`, two-step unlock,
  stale digest, strict bodies, the CSRF guard, read-only without the flag).
- **4c·2a:** a headless-Chromium harness (real Uvicorn, `--enable-writes`, stubbed
  jobs): the editor ran a job and its alert step was refused; anonymous was read-only;
  the admin cleaned via preview → confirm; every action was audited.
- **4c·2b:** 6 tests + a headless harness (`--config-writes local`): the editor saved
  (file + `.history`), stopped its job; operator saw Audit; only admin saw Delete.
- **4d:** 6 tests + headless: Tune opened `/tune/alpha/orders`; the editor's Apply
  rewrote the file; the reader got the preview note.
- **0.86.0:** a DuckDB demo (one family of 3, two undeclared table pairs, a spike)
  sent one grouped alert to a local webhook; headless Chromium showed the open group,
  the map and the Related strip.
- **Not verified on real state:** events, learned links, the lint, grouping, incidents
  and detector scope never ran on production state or in a real Slack / Mattermost.

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| Real-data check: events, links, lint, grouping/incidents, detector scope on prod state | Waits on the author | private STATE |
| RFC 0001 done through 4e; next: a real deployment behind a proxy | Waits on the author | `docs/rfcs/0001-hosted-control-plane.md` |
| RFC 0003 phase 4 · make `--engine profile` the default | Waits for real use | `docs/rfcs/0003-autotune-v2-profiles.md` |
| #144 Trino source-only backend; #133 SQLite WAL state store | Backlog | issues |
| Moving production state behind the gateway: **no state copy**. Reprocess on PostgreSQL with `--steps load,detect`, and switch the schedule when nothing is alerting. | Waits on the author | private STATE |

## The next step

1. **Backlog is empty of planned items:** RFC 0001 is complete through 4e, Trino (#144)
   and SQLite (#133) shipped. Next: RFC 0003 phase 4, or the open issues by priority.
2. **Production:** lineage + alert grouping are live (private STATE); watch the first
   grouped message.

## Open issues

- #144 Trino as a source-only hybrid backend.
- #133 SQLite as a WAL state store.

## What the author needs to do

1. **Pin detectkit in production** (see the private STATE). The next image build will
   otherwise pull 0.87.1 by itself. That is safe (all new behavior is opt-in), but upgrade
   when you choose.
2. **Try grouping in a real Slack / Mattermost:** set `correlation.alert_grouping: {}`
   on a project whose slices declare `lineage`, and run it twice.
3. **Route detectors where it matters:** a band + floor metric can now send the floor
   to on-call with `alerting[].detectors`. That block's alert state starts fresh.
4. **On the gateway deployment:** start `dtk serve` with `--overview-refresh 30`, and
   add `web_url: ${DTK_WEB_URL}` + the variable on the prod scheduler for alert links.
5. **Prod reads work** (the read-only MCP, address in the private STATE). The prod
   project declares no `lineage` yet: see item 6.
6. **Declare `lineage`** on the partition slices in prod (grouping needs it; the
   Families view's looks-derived list is the draft).
7. **For the gateway deployment:** a bot account and a fine-grained PAT for the config
   repo, a small PostgreSQL, the MCP route, and a proxy in front of `/ui` that adds the
   bearer and the identity header (with `--enable-writes` the page then acts by role).

## What not to do

- **Nothing company-specific in this repo**, STATE included. Real names and the internal
  tracker go to `../detectkit-private/`; here only `Case C-NNN` plus a synthetic shape.
  `/close` runs the leak check.
- **Don't grow the core `architecture.md`.** A subsystem's facts go into its
  `.claude/rules/areas/` file; each rules file stays under 40 000 characters (`wc -m`).
- Don't merge anomaly episodes on time overlap alone, infer lineage statistically, or
  group no-data / error alerts.
- Don't compute events inside `build_report_payload`: it must stay project-free for
  `dtk run --report`.
- Don't name new tools `*_incident*`: `get_incidents` already means `dtk tune` labels.
  The cross-run reads are "alert groups".
- Don't filter detector scope in the SQL fetch. `_OrchestratorBase._scoped` is the one
  seam shared by live and replay.
- Don't add a root `.dockerignore`. It silently strips the docs-site build context.
- Don't make `dtk mcp` / `dtk serve` writable by default, and don't tag before CI on
  `main` is green (`publish.yml` has no test gate).
- When killing a background server, don't use `pkill -f` / `pgrep -f | kill` with a
  pattern from the same command line: it kills the calling shell. Use a script file and
  its `$!`.
- Don't run a release script that checks out branches while the working tree has
  uncommitted work. Release by SHA on `origin/main`.
- Don't edit `website/src/content/docs/` (generated) or chase local `pre-commit` drift.

# State — 26 December 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.104.4** (2026-12-15) on PyPI and as `ghcr.io/alexeiveselov92/detectkit:0.104.4`.
  `main` is ahead of it only by the website: `[Unreleased]` holds the new landing.
- **`dtk serve` runs in production** (details private): read-only, behind an MCP gateway and
  an SSO proxy, 14 metrics, v0.104.4 confirmed on 2026-12-26 by its own `get_server_info`.
  Alerts there link to the web app through `web_url`.
- **The site** https://dtk.pipelab.dev shows the new landing (#250) since 2026-12-26.
  **Its automatic deploy is broken:** see "What the author needs to do", item 1.
- Every RFC is shipped except RFC 0001 phase 5 (own runs), deferred. No RFC is open.
- Everything since 0.68.0 is opt-in or read-only. No `detector_id` and no existing
  `alert_config_id` changed.

## What this session did (2026-12-13 – 2026-12-26)

The author used the web on real data and reported what was slow or wrong.

- **v0.101.2 – v0.102.0** (#239, #240): a steady `/api/v1` parity test; Incidents 6.2 s → 1.7 s;
  read-only Settings show the form; the server names a database error instead of "no data yet".
- **v0.103.x** (#241 – #243): the metric chart about 5 s → 1 s; the logo goes home; a plain wheel
  scrolls the page; a live page reloads only the metrics a run has touched.
- **v0.104.0 – v0.104.2** (#244 – #246): answers shared by all viewers until the next run and
  computed ahead; any range cached, with `--overview-windows` / `-idle` / `-max-windows`;
  memory capped by `--read-cache-mb` (the shared answers had grown to 1.05 GB).
- **v0.104.3** (#248): the web app installs behind a cookie sign-in proxy.
- **v0.104.4** (#249): ranges ending now showed 0 alerts since v0.97.0 (the replay stepped off
  the metric's grid); false "stale" before each run.
- **The landing** (#250, website only): six steps, real screenshots, a live cockpit, computed
  detector charts, phone and tablet layouts. Its rules are in `.claude/rules/design.md`.

## How it was verified

- Each release: unit tests (2341 at v0.104.3), parity checks, green `main` CI before the tag.
- Speed, memory and the alert fix: on a local server over real production state.
- The landing: Chromium at 13 widths (320–1920), Firefox at 1440 and 390, keyboard, contrast;
  then the live site at 1440 and 390 with no page errors.
- **Not verified:** Safari and a real phone (landing, app install); an install behind the real
  SSO; a real chat message with "Open in detectkit"; the production site opened after 0.104.4.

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
| Noise in production: 8 of 14 metrics read as `noisy` over the last 7 days | New, not analysed | private STATE |
| Improvements from real use of the live `dtk serve` | Collecting feedback | private STATE |
| Bulk onboarding risks (above) | Deferred until real metrics show them | this file |

## The next step

1. **Look at the production noise** (numbers in the private STATE): which alerts were real,
   which came from repeats or one shared event, then tune the configs or fix the library.
2. **Candidates when needed:** `--threads` (once a run nears its interval); holidays in the
   baseline; a project/channel-level alert budget; a scheduled clamp run reading its clamp
   history from `_dtk_detections` (changes incremental flags: needs a decision); lean
   autotune results; Prophet/TimesFM (RFC).

## Open issues

None open.

## What the author needs to do

1. **Renew the site's deploy token.** `website.yml` builds the image, then its
   `notify-pipelab` job fails with 401, so doc and landing changes don't reach the site.
   Create a fine-grained token (repository `pipelab` only, Contents read & write), then
   `gh secret set PIPELAB_DISPATCH_TOKEN -R alexeiveselov92/detectkit`. Until then, after a
   merge that touches the site: `gh workflow run deploy-detectkit.yml -R alexeiveselov92/pipelab`.
2. **Around New Year,** set `suppress_until` on holiday-sensitive metrics.
3. **Look at the landing on a real phone and in Safari**, and at one real alert's link.
4. **Upgrading production** is one pull request in the config repo: the pin and the
   server image's base (version + digest) together; CI refuses a mismatch.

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
- Don't cap a server cache by entry count alone: a chart can hold megabytes. Cap by memory.
- Don't re-enable other services' deploy workflows in `pipelab`: they were switched off by
  hand on 2026-12-16. Only `deploy-detectkit.yml` is back on; ask the author about the rest.
- Don't release over a dirty tree; release by SHA on `origin/main`.
- Don't edit `website/src/content/docs/` (generated) or chase local `pre-commit` drift.

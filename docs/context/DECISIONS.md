# Decisions

What is decided and why. This file only grows: newest entries go at the bottom, under
the heading `## YYYY-MM-DD · title`. It is made for grep, so never read it in full.
Decisions driven by internal or company specifics go to the private
`detectkit-private/DECISIONS.private.md` instead.

The entries up to 2026-11-28 were carried over from the maintainer's assistant memory
when the context flow moved into the repository. Their dates are when each decision was
first made.

## 2026-06-12 · Correctness over backward compatibility

The user base is small: the maintainer's own production use plus early adopters. When a fix
needs a new `detector_id`, a new default or new stored-data semantics, choose the
correct design: detections simply recompute under the new id. Note the recompute
consequence in CHANGELOG's Migration section. Don't build migration tooling unless asked.
Precedents: v0.7.0 hashed every result-affecting param into `detector_id`, and v0.7.0 scaled
MAD by ×1.4826. Rejected: compat shims. *Refined 2026-11-28 (below):* new big features
still ship default-off.

## 2026-06-19 · Messages are alert-centric

The alert is the primary entity in a notification, and the anomaly is supporting
evidence. The same anomaly means different things under different rules
(`min_detectors` × direction × `consecutive_anomalies`). Messages lead with the alert
and the rule it fired on, and keep CONFIGURED and OBSERVED apart: never fuse policy `same`
with observed `down`. Rejected: the old "Anomaly detected: …" framing.

## 2026-06-24 · `dtk tune` write-back: localhost server, versioned archive, PyYAML re-emit

- Apply goes through a `127.0.0.1:0` server with a one-shot token and
  validate-before-write.
- The previous YAML is archived verbatim to `metrics/.history/<metric>/<stamp>.yml`.
- The metric is re-emitted with `yaml.safe_dump`. Comments are lost, but the archive keeps
  them.

Rejected: a round-trip YAML dependency, because the repo is PyYAML-only by principle.

## 2026-06-24 · Maintainers build improvements; issues are for bugs and deliberate deferrals

A good in-scope improvement is implemented now: in the same PR if it is small and
related, or a follow-up PR if it is separable. A separate issue is filed only for a real
bug found off to the side, or when deferring is the explicit decision. Resolving an
issue means two things: `Closes #N` in the PR, and a resolution comment on the issue (root
cause, fix, PR link). The issue/PR timeline is how the maintainer reads the repo's history.

## 2026-06-28 · Autotune and the labeler fold into `dtk tune`

`dtk tune` has four modes: Tune, Review, Label, Autotune.
- The standalone `dtk autotune --label` labeler was retired (v0.42.0).
- Autotune-in-tune runs the real engine server-side (v0.43.0, shared
  `autotune/runner.py`). It is advisory and persists nothing, so the cockpit stays
  lock-free.

## 2026-07-01 · OSI: convert at the edges, never execute

OSI is an interchange format, not an execution engine, and its spec is an early draft
(0.1.x). So:
- `dtk osi import` scaffolds a native metric and compiles only provably additive
  measures;
- `export` is a **one-way carrier**: import never reads `custom_extensions[detectkit]`
  back;
- `ai_context` is the piece with value today.

Rejected: a runtime OSI→SQL compiler. Deferred: a live `osi_source` binding, until OSI
1.x and a real Cube pilot exist.

## 2026-07-10 · Declined after the anomaly-window article work

- Declined: MEDIFF (our seasonality multipliers ≈ its conditioned baseline); spectral
  residual in the library (measured weaker on synthetic and on NAB — `benchmarks/README.md`);
  transformers and autoencoders.
- The band before the warm-up stays hidden **by design**, for incremental-run parity.
- Autoreg v1 has no seasonality, smoothing or weighting, by design.

Don't revisit any of this without new evidence.

## 2026-07-11 · `loading_delay` for late upstream data (Case C-001)

An upstream layer can finish minutes after the interval closes. A bucket loaded early is
then persisted half-full forever, because resume never re-reads it. Decided:
- `loading_delay` (metric → project → 0) shifts the load "now" bound and the alert step's
  last-complete-point.
- An explicit `--to` bypasses it.
- No `_dtk_metrics` column was added: there is no schema-migration mechanism, and
  `ensure_tables` only creates missing tables.

Rejected: SQL-side `WHERE ts < now() - …`. It is gap-filled as NaN and false-fires
no-data anyway.

## 2026-07-12 · Database breadth is built proactively; source-only seam

With a tiny star count and no published articles, demand signals can't precede
distribution. "Works with your warehouse" is the adoption filter.

Order:
1. Snowflake ✓, BigQuery ✓, MotherDuck ✓.
2. Trino (#144).
3. Then decide Databricks. It allows mock-only CI: the Free Edition AUP bars automation,
   and no emulator exists.

Other databases:
- Redshift = a postgres-wire recipe first.
- MSSQL and Athena are parked.

Warehouses are **source-only** (hybrid mode), because they punish frequent small
writes. Every backend PR also updates the landing badges, README, docs, install extras and
init-claude enumerations.

## 2026-07-12 · Do not build

Rejected as researched anti-patterns:
- an incoming HTTP run-trigger API (it contradicts `dtk ui`'s subprocess philosophy);
- a first-party Airflow provider (peers document BashOperator);
- OpenLineage (premature);
- an Opsgenie channel (sunset);
- Grafana OnCall OSS (archived);
- WhatsApp Business;
- Oracle, Druid and Pinot backends.

## 2026-07-12 · `dtk mcp` is read-only by enforced design

The MCP server opens managers with `create_manager(ensure_locations=False)`, never calls
`ensure_tables`, and has no write, DDL or subprocess paths. The startup `--select` is an
access scope. The pipeline never imports it. *To be revisited by RFC 0002 (MCP control
plane): read-only stays the default; any write capability is an explicit opt-in.*

## 2026-07-13 · Distribution sequence and analytics

Sequence:
1. Repo polish, topics and a GIF.
2. MCP registry and awesome-list PRs.
3. An English long-form article.
4. Show HN, DevHunt and Reddit in the same week.
5. Newsletters and communities.
6. CFPs.

Repo and landing polish must precede the launch: about 92% of HN conversion happens
within 48 hours. Analytics: GoatCounter (free for OSS) plus a few events, the GitHub
Traffic API export (14-day window) and pypistats. Rejected: Plausible (no free tier) and
the Cloudflare beacon. Avoid claiming "data observability" or enterprise parity.

## 2026-07-15 · The website playground is the `dtk tune` cockpit

`/playground/` is a literal instance of `report/tune.ts` fed a synthetic `TunePayload`
with the three server hooks nulled. The shared imports are the contract, and the
`website` CI job fails on stale bundles. Rejected: maintaining a forked demo shell, which
had drifted badly.

## 2026-11-28 · Docs style

These rules were followed earlier and are recorded here:
- no decorative emoji in authored docs; keep arrows, monochrome glyphs and literal CLI
  output;
- advanced caveats go in `reference/` pages flagged "Advanced", never in intros;
- the README is for newcomers: no "What's New" blocks and no hardcoded versions (use the
  PyPI badge); history goes in `CHANGELOG.md`;
- every behavior change updates all three doc surfaces: the dev rules, the
  `cli/assets/claude` assets and `docs/`.

## 2026-11-28 · Context lives in the repository; private context in a private sibling repo

The maintainer works from different computers, and assistant memory is tied to one
machine. Decided:
- `STATE.md` is rewritten at every `/close`;
- `/start` and `/close` live in `.claude/commands/` (not `rules/`, which publishes to the
  docs site);
- decisions are recorded in this file and big features get RFCs in `docs/rfcs/`;
- real production cases, environments and company specifics live in the private
  `detectkit-private` repo, cloned next to this checkout;
- the public repo cites real cases by ID (`Case C-NNN`) with synthetic shapes only;
- a denylist leak check (`detectkit-private/scripts/check-leaks.sh`) runs at `/close`.

Rejected:
- kit-style `PLAN.md` and `BACKLOG.md`, because GitHub issues and RFC phases cover them;
- one-line-per-date CHANGELOG entries, because CHANGELOG stays Keep a Changelog;
- a gitignored private folder, which is machine-local and one `git add -f` from a leak.

## 2026-11-28 · Big features ship as opt-in phases behind an RFC

detectkit runs in production. A feature that spans sessions or changes a contract gets an
RFC first. Each phase is a separately releasable PR, off by default: existing configs
behave byte-identically, and new fields join config ids only when set (the
`anomaly_window` precedent). This narrows the 2026-06-12 entry: breaking changes remain
acceptable for correctness fixes, not as a side effect of new features.

## 2026-11-28 · The hosted platform comes before anomaly clustering

The next big feature is a hosted control plane, `dtk serve` (RFC 0001). It is a web
platform per installation plus an MCP that agents use to drive it through a company MCP
gateway. Anomaly correlation and clustering moves to RFC 0002. The maintainer's choices on
the RFC's forks:
- **The external scheduler stays the runtime in v1.** The platform is a control plane.
  Own runs are decided later against the whole analytics architecture (merge with an
  existing runs platform, or integrate), not invented in isolation.
- **Config changes are pull requests,** opened by a bot that names the actor. Nothing is
  live until a person merges, and manual runs use the default branch only.
- **Roles are checked inside detectkit** from email lists. Read tools and write tools are
  separable by name, so a gateway can narrow further.
- **The platform serves projects, not a project.** Every query and action takes a
  `project`, even when an installation has one.
- **Browser sign-in behind the gateway is deferred** to the last phase. The MCP side
  reads a configured identity header and does not wait for it.

## 2026-11-28 · Autotune v2 is built for no labels (RFC 0003 accepted)

Batches of metrics will be onboarded on autopilot, and monitoring with many indicators
rarely has labels. Today's autotune was built around labels. The audit
(`benchmarks/README.md`) and real production series (Case C-002) showed what that does
on the no-label path: it drops the seasonal keys that matter, because the window is
capped by the CV fold budget below what any group needs. Decided:
- **Seasonal keys are chosen label-free.** The score is the held-out residual scale
  after same-combination medians. The keys are additive components or conjunctions.
  The lookback is derived from sample sufficiency (2–8 weeks), never searched.
- **A new `seasonal` detector** (a keyed baseline, clamp on) for metrics with keys.
  `autoreg` stays for metrics without a rhythm. This **reopens the 2026-07-10 MEDIFF
  decline**: the evidence is that the multiplier form can't engage on realistic
  history, and separate groups barely correct a strong multiplicative rhythm.
- **Labels only calibrate sensitivity,** within a false-alert budget. They never
  choose the model.
- **The new engine is opt-in** (`--engine profile`). It becomes the default only once
  exported real series agree.

## 2026-11-29 · Stakeholders read through detectkit's own tools, not the warehouse

A company MCP gateway can front both a warehouse / semantic-layer backend and
`dtk serve`. A person's client sees the union of the sets their group is granted, so
"warehouse or our own MCP" is not a choice of channel, only of which tools each group gets.
Decided:
- **Stakeholders** get detectkit's read set via a gateway set capped by the read-verb
  selector `^(list|get|query|replay)_`.
- **Analysts** get the read set plus the write sets (editor / operator / admin).
- **No `_dtk_*` data is exposed through the warehouse backend, and no curated event export
  is built for it.** The useful answers are replayed alerts, current-config detector ids
  and the label-free health status, which live in code. SQL over raw tables would
  re-derive them wrongly. A curated event table showed no clear advantage over the read
  tools.

Revisit only with a concrete need, such as a BI dashboard that must join alerts with
business data in SQL.


## 2026-11-29 · `/api/v1` mirrors the MCP read contract, not the `dtk ui` routes

RFC 0001 phase 4a. The platform's HTTP API answers with the same control-layer queries
and the same JSON contract as the hosted MCP read tools (ISO-8601 timestamps, no NaN),
not with the cockpit-shaped rows `dtk ui`'s `/api/stats` returns (ms-epoch). Decided:
- **One read contract for both doors.** The web app (4b) adapts to it rather than the
  API carrying two shapes of the same row. The parity is locked by a test per route.
- **The project lives in the path** (`/api/v1/projects/{p}/…`), since the web is
  multi-project. There is no "only project" shorthand as there is for MCP.
- **Read-only first.** `GET` only; writes reach `/api/v1` in 4c over the same role /
  two-step / audit paths the MCP write tools use, never a second write path.
- **Strict query strings.** An unknown parameter is a 400, so a typo can't silently
  fall back to a default.


## 2026-12-01 · The platform web is the `dtk ui` bundle in a read-only platform mode

RFC 0001 phase 4b. `dtk serve` serves the same committed `ui.js` as `dtk ui` at
`/ui/{project}`, not a second frontend. Decided:
- **One bundle, two modes.** The boot payload's `platform` block switches the page to
  `/api/v1` (ISO rows adapted to the cockpit's ms-epoch shape at the fetch edge) and to
  read-only. The write callbacks in the table and the detail view became optional, so a
  read-only page simply doesn't pass them. 4c adds writes by passing them again over
  `POST /api/v1`, not by forking the page.
- **One page per project, switched by navigation.** A link names the project and the
  window (`/ui/{p}?window=`), and a page never holds state for two projects.
- **The browser goes through a proxy that adds the bearer.** The page doesn't take or
  store the token itself: the shared bearer stays out of people's browsers. Until the
  person's identity lands (4e), a trial uses `--insecure-no-auth` on loopback.
- **Seamless refresh is its own PR (4b·2).** It needs a server-side per-metric summary,
  which is a new piece of state, not a frontend change.


## 2026-12-01 · Metric lineage is declared, never inferred (RFC 0002 accepted)

Automatic onboarding will bring many metrics built as a measure plus its slices, and
they correlate by construction. Case C-003 measured why statistics can't sort this out:
a total correlates with its dominant slice at 0.998 but with a minor slice at 0.84,
inside the 0.72–0.83 of genuinely different measures. Decided:
- **Structural relations are declared** in a per-metric `lineage:` block (`measure` +
  `slice`, or `ratio`), validated at load. `lineage: required` makes it a guarantee for
  generated metrics, since the generator builds the SQL from the measure and the slice.
- **Learned co-anomaly links are advisory and never computed inside a family.** A
  "looks derived" lint is a safety net, not the guarantee.
- **Incidents are computed on read first**; alert grouping is the last phase, opt-in.
- Phase 0 is a synthetic benchmark whose headline score is the derived-confusion rate.


## 2026-12-01 · Time overlap shows, never merges (RFC 0002 phase 0)

The correlation audit (`benchmarks/correlation_audit.py`) measured "merge every alert
that overlaps in time": F1 0.91 at 13 metrics, precision 0.18 at 43, because unrelated
events that happen together get welded into one incident. Decided:
- **Incidents merge only on an edge with a reason:** lineage, a shared source table, a
  learned co-anomaly link, or a link a person declared.
- **Episodes that merely overlap are listed on the incident as "also anomalous at the
  same time"**, visible to people and agents, never merged.
- The same audit confirmed the lineage decision: without it 11–22 % of learned links
  are structural, and with one week of history lineage is what groups at all (F1 0.66
  vs 0.48).


## 2026-12-03 · Correlation scopes bound inference, not declarations (RFC 0002 phase 2)

`correlation.scope_tags` splits a project into scopes (a metric is in the scope of each
listed tag it carries, else in one "rest" scope). Decided:
- **Same-source relations and the shared-dimension rule are judged per scope.** A
  calendar grid every metric of one product joins is a dimension of that product even
  when it is under half of the whole project; judged project-wide it would weld the
  product's metrics together.
- **Declared lineage crosses scopes.** It is a statement about what a metric counts;
  a scope exists to stop *inferred* edges and overlap listings from spanning unrelated
  products, not to override a declaration.
- **`also_anomalous` stays within a scope**: two products breaking at once is noise
  for each other's events.
- **The report's events list is computed only by doors that see the project** (`dtk
  ui`, `dtk serve`). `build_report_payload` stays project-free, so `dtk run --report`
  (often one selected metric) is unchanged rather than showing a misleadingly empty
  list.


## 2026-12-03 · Learned links: alert-like episodes, replaced each run, opt-in to group (RFC 0002 phase 3a)

`dtk correlate` learns co-anomaly links. Decided:
- **The unit is an alert-like episode**: the alert quorum held for at least the block's
  `consecutive_anomalies` points. That is the audit's unit (alerts), without its
  cooldown. Raw episodes were rejected because a noisy metric makes one-point blips by
  the hundred (the phase 2 smoke saw 150 in 30 days), which dilutes the lift.
- **No-data episodes never teach a link.** An outage co-occurs with every metric on one
  database. That is infrastructure, and the same-source edge already covers it.
- **Same-source pairs are learned; lineage pairs are not.** A same-source link adds
  evidence and the lag at no risk. Inside a family it would be the false evidence the
  RFC exists to prevent.
- **Each run replaces the table**, so a link that stopped holding disappears. A run
  over a window with no stored data writes nothing, so a wrong `--profile` can't wipe
  the set.
- **Grouping by learned links is opt-in** (`correlation.learned_links`). Links are
  statistics and can be wrong, so turning them on changes which events people see.
  Off, they are evidence in `get_related_metrics` only.


## 2026-12-03 · The "looks derived" lint gates on flags, confirms in the project file (RFC 0002 phase 3b)

`dtk lineage check` adds the lint to the static lineage check. Decided:
- **A flag fails the gate (exit 1)** until someone declares the lineage or confirms the
  pair. A warning-only lint would be ignored by an onboarding pipeline, which is the
  reader the RFC names.
- **Confirmation lives in `correlation.independent`** (project), as a list of pairs.
  The lint is a pair-wise, project-wide statement, and a metric-level key would need a
  lineage block on metrics that declare nothing. Rejected: an ignore file next to the
  metrics (one more place to look).
- **The lint is scope-bound and same-interval only.** It is inference, and scopes bound
  inference. A derived metric shares its source's grid, so a mixed-interval pair has no
  point-wise containment to test.
- **No stored state skips the lint instead of failing.** A fresh project must pass the
  gate before its first run; the static check still runs.
- **`get_related_metrics` computes `looks_derived` on read** (30 days, that metric's
  pairs only) rather than storing it: the lint is cheap, and stored flags would go stale
  as soon as someone declares the lineage.


## 2026-12-03 · Alert grouping folds by declared lineage, per channel, without waiting (RFC 0002 phase 4 design)

Phase 4 is the first part of RFC 0002 that changes what reaches a channel. Decided:
- **Fold, not annotate.** A firing total carries its slices in one message ("Also
  alerting"); a metric opts out with the metric-level `alert_grouping: false`. Rejected:
  annotating every metric's own alert (still one message per metric, the storm the RFC
  is about).
- **No waiting across runs.** The first message goes out at the end of the run that
  decided it; `window` is how long a resolved incident stays joinable, not a
  `group_wait`. Under a scheduler, waiting for the next run would add a whole interval
  of latency to every page. Grouping within a run is a buffer flushed after the last
  metric.
- **Declared lineage only.** Same-source and learned links stay read-side: a statistic
  that can be wrong must not silence a page, and the alert path then needs nothing
  from `control/` or sqlglot. A ratio groups with its numerator's family, so every
  metric has one group.
- **Per (family, channel).** Folding never drops a delivery: a slice routed to a
  channel the total doesn't reach still alerts there on its own.
- **The decision is untouched; state is stamped at flush.** Cooldown, recovery, ids and
  the replay stay per metric. Stamping only after delivery keeps at-least-once: a run
  that dies before the flush re-fires next run.
- **Two steps.** 4a groups within one run with no new table; 4b adds
  `_dtk_incident_state` (follow-ups, one incident recovery, a per-family lock), created
  only when grouping is on.

## 2026-12-09 · Contributor context: an always-loaded core plus path-scoped area files

**What.** `.claude/rules/architecture.md` keeps only the shape, the pipeline, the module
map, idempotency, the design decisions, a routing table and the cross-cutting contracts.
Each subsystem's section moved verbatim into `.claude/rules/areas/<area>.md` with `paths:`
frontmatter, so Claude Code loads it only when a session touches matching code. CLAUDE.md's
per-feature Quick reference moved to `areas/features.md`. Each rules file stays under
40 000 characters.

**Why.** The core plus CLAUDE.md had grown to ~193 KB, loaded into every session whatever
it worked on, and grew with each release. After the split ~48 KB is always loaded. The
same split in ab-analysis-kit (its PR #135) lost nothing and kept sessions on topic.

**Rejected.** Trimming the text (loses facts that bit before); one file per module (too
many tiny files, the routing table would become the new monolith); `@`-imports from
CLAUDE.md (they load eagerly, so nothing is saved).

## 2026-12-10 · RFC 0002 phase 4b: incident state across runs, as built

- Grouping membership counts the **project's** enabled grouped metrics, not the run's:
  a `--select` of one slice must join its family's open incident. A lone member with no
  incident open still sends its own unchanged message.
- Expiry is **lazy**: an open incident idle for `max_open` is written `expired` the next
  time its family flushes, with no message. No sweeper job.
- The follow-up and the incident recovery reuse the group section: an optional
  `AlertData.incident_note` replaces its title. No new renderer section, and nothing
  renders differently without a note.
- The incident recovery is gated on the **incident lead's** stored
  `notify_on_recovery`. Grouped members' recoveries are evaluated without it so the
  incident knows who is still anomalous; a non-notify block never sends on its own.
- A held family lock is waited ~5 s, then the flush proceeds: never drop a decided
  alert over a lock (delivery stays at-least-once; worst case two incidents open).
- `dtk clean` drops a purged metric from incident members, not whole incidents.

## 2026-12-10 · RFC 0002 phase 4c: the reads are "alert groups", not "incidents"

The RFC named them `list_alert_incidents` / `get_alert_incident`. Shipped as
`list_alert_groups` / `get_alert_group`: `get_incidents` already means the `dtk tune`
labels, and two "incident" tools with unrelated meanings would mislead an agent. The id
is the stored `incident_id` (the `--json` field keeps that name). An event's
`alert_groups` field is added only when non-empty, so the events read is unchanged
without grouping.

## 2026-12-10 · An alerting block names its detectors by type or position (#160)

**What.** `alerting[].detectors` is a list of detector types (`mad`) or 0-based positions
in `detectors:` (`1`). It is resolved at load, then turned into the detector ids, and the
orchestrator filters records by id where they enter (decision, streak, recovery, replay).
Unset means all detectors, and the field joins `make_alert_config_id` only when set.

**Why.** `DetectorConfig` has no name, and adding one just for this would be a second
identity next to `detector_id`. A type covers the common case (one band, one floor).
A position covers two detectors of the same type, and the error for an ambiguous type
names the positions. Filtering in the orchestrator, not the fetch, keeps one seam for
live and replay.

**Rejected.**
- Detector ids in YAML: they are hashes, so nobody can write them.
- A `name:` on detectors: a new identity concept, out of scope here.
- Moving detectors under the alerting block: it would break every config and
  every `detector_id`.
- Silently skipping an unknown entry: a typo would leave a block that can never fire,
  so the selector is refused at load.

## 2026-12-11 · Autotune defaults to `engine: auto` (RFC 0003 phase 4)

- **Evidence:** Case C-002 re-run on fresh history (9 weeks, 8 metrics, no labels;
  tune on 60 %, judge on the last 3.5 weeks). `search` without labels dropped every
  seasonal key and went to 6σ: zero alerts on all 8. `profile` kept the keys, raised
  0–0.6 alerts a week, and 50–100 % of them landed on a hand-config alert.
- **Decision:** the default is `auto`, not `profile`: labels are exactly what the
  search optimizes against, so a labeled run keeps it; a `detector_types` list is a
  search-only constraint and keeps it too. Explicit `engine:` values are untouched.
- **Kept:** the `regime` advisory now runs in both engines (shared helper), so the
  switch drops no hint the user had.
- **Known gap:** `profile` is quieter than the hand configs (0.3–2.3 a week). The
  budget (`alert_budget_per_week`) is the knob; not changed without labels to judge.

## 2026-12-13 · A server heals its readiness; `/health` reports it but stays 200

- **What:** a read-only handle that couldn't read its `_dtk_*` tables at start re-probes
  on use (throttled to 10 s) and on each overview warm-up tick; once ready it stays ready.
  `/health` carries the cached `tables_ready` per project and still answers 200.
- **Why:** a pod that starts before its network policy or database grant is in place
  answered "no data yet" until restarted, with green probes — invisible and manual.
- **Rejected:** failing `/health` on `tables_ready: false` (a project before its first
  `dtk run` is a working server; probes would kill it); a background prober thread per
  project (the warm-up thread and requests already cover it); probing on `/health`
  (it must touch no database).

## 2026-12-13 · Bulk onboarding: wait for real failures before building more

- **What:** no new work on the risks of onboarding many diverse metrics (holidays, short
  history, sparse counts, level shifts, direction, alert volume, run time, drift) until
  real metrics show which ones matter. The list lives in `STATE.md`.
- **Why:** the `profile` engine's evidence is a synthetic set written with its recipes
  plus 8 similar real metrics; guessing which gaps matter would build the wrong things.
- **Rejected for now:** a stress audit on synthetic "bad" shapes; holidays in the
  baseline; a project-level alert budget; `--threads`. Each stays a candidate.

## 2026-12-14 · `dtk serve` shares computed answers; the operator sets what stays warm

- **What:** charts, Incidents and overview rows are computed once per project and reused by
  every viewer until a run touches the metric (at most 5 minutes for a range ending now).
  Any range is cached once opened. `--overview-windows` (default `7d`), `--overview-idle`,
  `--overview-max-windows` and `--read-cache-mb` (default 256) are the knobs.
- **Why:** every visit recomputed everything, and a hardcoded preset list missed the ranges
  people really used. The first version was capped by entry count (256) and reached
  1.05 GB on 14 metrics, so the cap is by memory and a newer version replaces the older one.
- **Rejected:** warming every range (each one recomputes all rows about every 5 minutes);
  raising the pod's memory limit instead of bounding the cache.

## 2026-12-15 · The web app has no service worker

- **What:** installing works through the manifest alone, fetched with credentials so that a
  cookie sign-in proxy lets it through.
- **Why:** Chrome no longer needs a service worker to install, and an offline copy of live
  monitoring data would mislead.

## 2026-12-26 · The landing's cockpit is a sketch, not the detector port

- **What:** the landing's interactive cockpit is one small pure function on made-up data
  (`website/src/scripts/landing/cockpit.ts`), rendered at build time and again in the browser.
- **Why:** it has to load with the page and teach one idea (threshold against false alerts).
  `/playground/` stays the real thing, with the parity-checked port.

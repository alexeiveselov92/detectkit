# RFC 0001 · Hosted control plane: a web platform and an MCP that drives it

**Status:** Shipped (phases 1–4) — phases 1–3 in v0.68.0 ✅ 2026-11-29 · phase 4: 4a v0.69.0, 4b v0.70.0, 4b·2 v0.83.0, 4c v0.84.0–v0.88.0, 4d v0.89.0, 4e v0.90.0 ✅ 2026-12-11 · phase 5 (own runs) deferred · **Epic:** — · **Cases:** —

## Problem

detectkit is operated today by one person at one terminal:

- `dtk ui` is a **localhost** cockpit: bound to `127.0.0.1:0`, a one-shot URL token, one
  DB connection behind a lock, in-memory job history, and it dies with the terminal.
- `dtk tune` is a second localhost server on a random port, spawned per metric.
- `dtk mcp` is a **stdio, read-only** MCP server (10 tools). An assistant on the same
  machine can ask questions but never act.
- A config change means a checkout, an editor and a commit. Scheduling is external
  (cron, Airflow, Prefect, the GitHub Action running `dtk run`).

A team that runs detectkit in production wants one hosted **platform**:

1. **A web app per installation.** One URL for the team, with real identities. It reads
   the `_dtk_*` state directly, drives the pipeline (run / autotune / unlock / clean),
   manages metric configs and hosts the tune cockpit.
2. **An MCP through which agents drive the same platform.** People reach it from their
   own agents through their company's **MCP gateway**. An agent can answer "what fired
   this week and why", and it can also act: "retune this metric on the last 30 days and
   open the change", "load and detect the new metric", "pause alerting on X until
   Monday". It acts under the person's name and within their role.
3. **Several projects.** An installation serves every detectkit project it is given, not
   one, because a team that monitors two products shouldn't run two platforms.

The web and the MCP are **two doors into one service**. The MCP is not a second server
with its own path to the database.

## Prior art

How comparable tools pair a hosted app with an MCP server (researched 2026-11-28; all
public documentation):

- **The MCP server is a thin client of the platform.** Grafana (`mcp-grafana`), Prefect,
  Dagster+ and the Airflow 3 community servers wrap the platform's HTTP API, so RBAC and
  audit stay in the platform. Superset is the counter-example: its MCP talks to the
  metadata DB directly, so it had to rebuild per-tool RBAC and an action log of its own.
  → detectkit puts both doors on **one control layer** in one process, which gives the
  same single enforcement point without an extra network hop.
- **Transports: stdio for local use, Streamable HTTP for remote use.** The MCP spec
  (2025-11-25) has replaced HTTP+SSE with Streamable HTTP, and the gateways surveyed
  (Kong, Netskope, Portkey) require it. Azure APIM and IBM ContextForge still accept SSE;
  APIM flags it deprecated. → stdio `dtk mcp` stays, the hosted endpoint is Streamable
  HTTP, and SSE is not offered.
- **Writes are gated in layers.** Grafana has `--disable-write` plus per-category and
  per-tool switches. dbt-mcp has toolset flags plus `DBT_MCP_ENABLE_TOOLS` with a
  documented precedence. Superset has `MCP_DISABLED_TOOLS` plus per-tool permission checks
  that also filter `tools/list`. Metabase has OAuth scopes (`agent:content:write`, …) that
  never exceed the user's own permissions. Prefect's server is read-only by design.
  → a start-up switch, a role check per action, and a two-step rule for destructive
  actions.
- **The tool acts as the user, never as a shared identity.** Metabase, Superset and
  Dagster+ map the caller to a platform user, so platform permissions and audit apply.
  The MCP spec forbids passing the inbound token upstream (no token passthrough).
- **Enterprise gateways terminate OAuth themselves.** Kong validates audiences and maps
  claims to consumers; APIM validates the IdP token and can forward headers; Envoy AI
  Gateway can copy JWT claims into request headers. The backend then sees the
  gateway's own credential **plus the person's identity in a header**. No identity-header
  convention is standardized, so the header name must be configurable.
  → detectkit's first auth mode is the **trusted gateway**: a static bearer and a
  configured identity header. A full OAuth resource server, for clients that reach
  detectkit without a gateway, comes later.
- **Tool access is scoped per project.** Prefect asks which workspaces the client may
  read at consent; detectkit already has the `dtk mcp --select` scope.

## Design

### Shape: one process, two doors, many projects

```
 agent ─► MCP gateway (OAuth, groups, tool selectors) ─► /mcp      ┐
                                                                    ├─ dtk serve ─┬─► project A: metrics/ (git), _dtk_* state
 browser ─► front proxy / gateway (sign-in) ─────────► /, /api/v1  ┘  (control   └─► project B: …
                                                         /tune/…       layer)       + dtk subprocesses (jobs)
 local agent ─► dtk mcp (stdio, read-only)   — unchanged
 laptop      ─► dtk ui  (localhost)           — unchanged
```

- **`dtk serve`** is one process: the web app, the versioned JSON API, the MCP endpoint
  and the mounted tune cockpit. It is stateless across replicas, and all state lives in
  the projects' state databases. Several replicas may run behind a load balancer.
- **The control layer** (`detectkit/control/`, new) is the only seam both doors call. It
  is extracted from today's `ui/server.py` handlers and `mcp/tools.py`, which already
  share the read seams (`build_metric_row`, `replay_alert_events`, `load_datapoints` /
  `load_detections`, the labels readers) and the write seam (`ui/metric_files.py`, now `control/metric_files.py`). It
  has two kinds of entry point:
  - **queries** are pure reads over `_dtk_*` and the project files;
  - **actions** are every mutation. Each takes an explicit `actor` and `via`
    (`web` / `mcp` / `token`), checks the actor's role, and writes the audit log.
- **Projects.** The server is given a list of project roots. Each is an ordinary detectkit
  project (`detectkit_project.yml`, `profiles.yml`, `metrics/`) with its own state
  profile, unchanged. Every query and action takes a `project`. When only one project is
  configured, it is the default, and MCP tools accept the argument but don't require it.
  `list_projects` is the entry point for agents.

### What stays exactly as it is (default-off)

- `dtk ui` keeps its localhost and one-shot-token model and its behavior.
- `dtk mcp` (stdio) stays **read-only by enforced design** (DECISIONS 2026-07-12). Write
  tools exist **only** on the hosted endpoint, and only when `dtk serve` starts with
  writes enabled.
- `dtk run` / `autotune` / `clean` / `tune` behave as before. Nothing changes in the metric
  config shape, `detector_id`, `alert_config_id`, alert decisions, exit codes or the
  `--json` summary.
- The platform's own tables (below) are created **only** by `dtk serve`, never by the
  pipeline's `ensure_tables()`. A project that never runs the platform gets no new tables.

### Running it

- **Settings** come from flags and environment variables (12-factor; a container image
  is the deployment unit), never from `detectkit_project.yml`, whose shape does not
  change. These are: the project roots, the auth mode and its header name, role lists,
  the writes switch, and the config-write mode.
- **The state backend must be served.** A local DuckDB file is single-writer (the
  run-then-look caveat), so `dtk serve` refuses it as state. ClickHouse, PostgreSQL,
  MySQL/MariaDB and MotherDuck are accepted. Hybrid sources are unchanged.
- **DB access** goes through a small pool per project instead of `dtk ui`'s single
  connection behind `db_lock`, so reads run concurrently.
- **Every MCP call is bounded.** A gateway typically waits for every backend of a route,
  so one stalled backend can hold the whole route. No tool may block on pipeline work:
  `run_pipeline` / `run_autotune` start a job and return its id, and `get_job` polls it.
  Reads carry the existing fetch clamps.
- **Health.** `GET /health` takes no auth, touches no database, and reports the version
  and the configured projects.

### Packaging: the same library, an optional extra

The platform ships inside the detectkit wheel, like `dtk ui` and `dtk mcp` do today.
There is no second package and no separate frontend to deploy.

- **Code.** A new `detectkit/serve/` package holds the HTTP app, the MCP endpoint and the
  auth middleware, over `detectkit/control/`. It is isolated like `mcp/` and `semantic/`:
  the pipeline never imports it (an isolation test guards this), so a scheduler running
  `dtk run` is unaffected by its presence.
- **Dependencies.** An optional extra, `detectkit[serve]`: the MCP SDK (already the `[mcp]`
  extra) and the ASGI server it brings (Starlette, Uvicorn). The core install stays as
  light as today. Without the extra, `dtk serve` prints an install hint, the way `dtk mcp`
  does.
- **The web.** The frontend is a committed, prebuilt JS bundle in the wheel, the same
  discipline as `ui.js` / `tune.js` / `report.js`. Installing needs no Node, and the
  `website` CI job fails on a stale bundle.
- **The image.** This repository publishes a generic container image built from the
  released wheel with the `serve` extra and the server-backend drivers. A team's own
  image layers its projects (the metric YAML, `profiles.yml` with secrets from the
  environment) on top, or mounts them. The same image can run `dtk run` for a scheduler,
  so one version covers both.

Versioning follows: the platform, the CLI and the pipeline release together under one
`vX.Y.Z`, so the control layer can't drift from the code it drives.

### Identity and roles

- **Trusted-gateway mode (first).**
  - `/mcp` requires a static bearer (`DTK_SERVE_MCP_TOKEN`), the credential the gateway
    sends.
  - The person is read from a configured header (`--identity-header`, e.g. a gateway's
    claim-to-header email).
  - The web's requests read the same header from the front proxy, so both doors name the
    person the same way.
  - The service trusts that header, which is safe only if nothing but the gateway can
    reach it (a network policy). The docs say so plainly.
- **No identity, read only.** A request without the identity header can still read, but
  every action is refused. This mirrors how a site behind a sign-in degrades when the
  proxy names no one.
- **Roles** are email lists from the environment, enough for v1:
  - anyone identified may **read** and save **incident labels**;
  - `editors` may change configs (each change becomes a proposal, see below) and run
    `load,detect`;
  - `operators` may also run alerts and unlock (advisory autotune, which changes
    nothing, is an `editor` action; see 3d);
  - `admins` may also delete metrics and run `clean --execute`.

  Per-folder ownership waits for a real need.
- **The gateway may narrow further.** Read tools and write tools are separable by name
  (below), so a gateway's per-route or per-group tool selector can withhold all writes
  from a group without detectkit knowing.
- **Later:** a full OAuth 2.1 resource-server mode (RFC 9728 metadata, audience
  validation) for clients that reach detectkit without a gateway, and service tokens for
  CI.

### Config changes are proposals, not writes

Metric YAML stays the source of truth (detectkit is dbt-like), and in production the
YAML that runs is the YAML on the project repository's default branch. A platform writing
to its own working copy would change nothing in prod. So the hosted config-write mode is
**`pr`**:

- every change goes through the existing `metric_files` seam (validate config and
  detector params → refuse on error), then lands as a branch with one commit and a pull
  request. A bot identity opens it, and the PR body plus a commit trailer name the
  actor;
- nothing is live until a person merges, and the repository's own CI and review decide;
- the web and the MCP show the open proposal for a metric (its diff and link). The
  existing `digest` check refuses a proposal built on a stale file;
- `tune` / `autotune` stay advisory (they compute and re-seed, persist nothing), and
  their Apply opens a proposal;
- a simple single-box installation can choose `local` instead (write in place with the
  `.history` archive, exactly like `dtk ui`).

**Manual runs use the default branch only.** A job runs the config that production runs,
never an unmerged proposal. Otherwise detections under a new `detector_id`, or alerts,
could come from a config nobody approved. A proposal is previewed through the tune
cockpit's in-browser recompute, which writes nothing.

### Jobs, audit, two-step actions

- **Jobs** are still real `dtk` subprocesses, as in `dtk ui`: the server never runs the
  pipeline in-process, and each job takes its own pipeline lock. What is new is that job
  records and a capped log tail persist in `_dtk_jobs`, so history survives a restart and
  any replica can answer `get_job`. One pipeline job per project runs at a time, which the
  pipeline lock enforces anyway.
- **Audit** goes to `_dtk_audit_log`, one row per action: `actor`, `via`, `action`,
  `project`, `target`, `params_json`, `result`, `job_id`, `created_at`.
- **Dangerous actions take two steps.** The UI already does this with the clean preview,
  the confirm strip and the delete name-echo. The control layer makes it a rule, so the
  MCP inherits it: `preview_*` returns what would change plus a short-lived confirmation
  token, and the action requires that token. This covers metric delete,
  `clean --execute`, unlock and alert suppression. An agent can't delete a metric in one
  call.

Both tables live in each project's state database. Only `dtk serve` creates them, and
`dtk clean --orphaned-metrics` excludes them, as it does `_dtk_autotune_runs`.

### MCP tool surface (hosted endpoint)

- **Read tools:** the 10 existing tools plus `list_projects`. The names keep the read
  verbs `list_`, `get_`, `query_` and `replay_`, so `^(list|get|query|replay)_` matches
  exactly the read set, and **no write tool may start with one of those verbs**. That
  makes a gateway's regex tool selector a reliable read-only ceiling. Every tool also
  carries `readOnlyHint` / `destructiveHint`.
- **Write tools,** each mapped to one control-layer action and one role:
  - `run_pipeline` (steps, selector, window) → job id; job state comes back through the
    read tool `get_job`;
  - `run_autotune` (advisory: the winner plus the merged YAML) →
    `propose_autotune_result`;
  - `propose_metric_change` / `propose_metric_create` → PR link;
  - `preview_suppress_alerts` → `suppress_alerts` (a proposal setting `suppress_until`);
  - `save_incident_labels`;
  - `preview_unlock` → `unlock`;
  - `preview_clean` → `clean`;
  - `preview_delete_metric` → `propose_metric_delete`.

  `preview_` is a write-side verb: it changes nothing, but it is only listed where writes
  are.
- **No tool sends an alert.** Only a pipeline run ever does.

### The web on the platform

The `dtk ui` frontend grows into the platform's web app over `/api/v1`: the overview and
detail across projects, the metric editor (whose Save becomes "open proposal"), the job
drawer, the audit view, and the tune cockpit mounted in-process under
`/tune/<project>/<metric>/` behind the same identity. The tune server is already
lock-free and persists nothing but proposals and labels. It keeps the bundle discipline:
a committed asset, CI-checked.

How the browser's identity reaches the service depends on the front proxy (open
question 1). The service only needs the identity header, so that choice is a deployment
detail, not a redesign.

## Decisions this reverses (scoped)

- *DECISIONS 2026-07-12 · Do not build: an incoming HTTP run-trigger API.* This is
  reversed for `dtk serve` only. The hosted platform exposes authenticated, audited
  actions, but each one still spawns the real CLI as a subprocess, so the subprocess
  philosophy holds. `dtk ui` stays localhost-only.
- *DECISIONS 2026-07-12 · `dtk mcp` is read-only by enforced design.* This is kept for
  stdio `dtk mcp`. The hosted endpoint gets write tools behind a start-up switch plus
  roles.

## Alternatives considered

- **An MCP server with its own DB connection** (today's `dtk mcp`, made writable).
  Rejected: two paths to the same state, two auth models and two audit trails. The MCP
  works through the platform.
- **The MCP as a separate service calling the platform's HTTP API** (the Grafana or
  Prefect shape). Rejected for now: one process with one control layer gives the same
  single enforcement point with one image, one address and one deployment. It stays
  possible later for local agents (stdio `dtk mcp` as an API client).
- **Configs in the platform's database instead of git.** Rejected: production runs the
  repository's YAML, and git review, history and CI are the reason detectkit is dbt-like.
- **Direct commits or pushes to the default branch.** Rejected for hosted mode: an agent's
  change would go live with no review. A PR keeps a person in the loop.
- **A separate `detectkit-platform` package** (the Dagster webserver shape). Rejected
  for now: the control layer is the library's own code, so two packages would need
  version pinning between them for no user benefit. An extra gives the same light core
  install.
- **Grow `dtk ui` in place (a `--host` flag).** Rejected: the localhost tool's safe
  defaults (bind 127.0.0.1, token in the URL, in-memory jobs) would become conditional
  everywhere. A separate command keeps them unconditional.
- **The platform owns scheduling now.** Deferred (open question 2). External schedulers
  keep working and are what users run today.
- **One platform per project.** Rejected: a team with two products would run, secure and
  register two of everything.

## Open questions

1. **The browser's sign-in.** ✅ Settled in 4e: the front proxy signs people in and
   detectkit verifies its signed assertion. Two options were:
   - the front proxy or gateway signs people in and forwards a verified identity header
     (the preferred shape: no sign-in code in detectkit);
   - detectkit signs people in itself through OIDC.

   The MCP side does not wait for this.
2. **Own runs.** v1 keeps the external scheduler as the runtime and the platform as the
   control plane. Later, either the platform runs schedules itself, or it hands runs to an
   existing runs platform. This is to be decided against the whole analytics
   architecture: merge into one system, or integrate two. Nothing is invented without
   that justification.
3. **The PR's author.** v1 uses a bot identity naming the actor. A person's own forge
   identity would need a per-user credential that a gateway doesn't pass.
4. **Roles.** Are four email lists enough until a real per-folder ownership case appears?
5. **Naming:** `dtk serve` vs `dtk platform`.
6. **How stakeholders reach the results** — decided 2026-11-29 (DECISIONS.md).
   - **Stakeholders get detectkit's read set** through a gateway set capped by
     `^(list|get|query|replay)_`.
   - **Analysts get the read set plus the write sets.**
   - **No export to the warehouse backend.** The answers stakeholders need come from
     replay and current-config logic, which raw tables can't carry, and a curated event
     table showed no clear advantage over the read tools.

## Phases

Each phase is a separately releasable PR, opt-in, with existing commands byte-identical.

- [x] **Phase 1 · Control layer.** Extract `detectkit/control/` (queries + actions with
  an `actor`, project-aware) from `ui/server.py` and `mcp/tools.py`. Both keep their
  behavior and tests. No user-visible change.
- [x] **Phase 2 · `dtk serve` with read-only MCP.** Multi-project, `/health`, trusted-gateway
  auth (bearer + identity header), the 10 read tools + `list_projects` over Streamable
  HTTP (stateless, string ids echoed, bounded), the refusal of a local DuckDB state file,
  and a container image. This is the first deployable piece: agents read through the
  gateway.
- [x] **Phase 3 · Actions.** Agents drive the platform. Shipped in four PRs, each behind
  the start-up switch `--enable-writes` (off: the endpoint stays exactly phase 2):
  - [x] **3a · Jobs, audit, roles.** `_dtk_jobs` and `_dtk_audit_log` (created only by
    `dtk serve` with writes on), the four role lists, signed two-step confirmation
    tokens, and the tools that need no config change: `run_pipeline`, `get_job` /
    `list_jobs`, `preview_unlock` → `unlock`, `preview_clean` → `clean`. Writes need a
    served state database even with `--allow-local-state`.
  - [x] **3b · Config proposals.** `pr` mode (branch + commit + pull request by a bot
    naming the actor, GitHub REST only — a bot account's token, chosen over a GitHub
    App for v1) and `local` mode; `get_metric_source` / `list_proposals`,
    `propose_metric_change` / `propose_metric_create`, `preview_delete_metric` →
    `propose_metric_delete`. Default-branch-only runs.
  - [x] **3c · Alert suppression and labels.** `preview_suppress_alerts` →
    `suppress_alerts` (a proposal setting `suppress_until`, edited in place so the
    diff is one line per block) and `save_incident_labels` (a new versioned
    `incidents/<metric>/` file, since the project is a read-only checkout).
  - [x] **3d · `run_autotune`.** Advisory autotune as a background job whose
    result is the winner plus the merged YAML (`get_job` → `proposal`), turned
    into a change by `propose_autotune_result`. It runs as its own subprocess
    (`python -m detectkit.control.advise`) rather than in-process: the engine is
    CPU-bound Python and would stall every other tool call. It is read-only, takes
    no lock and sits outside the one-pipeline-job gate. Role `editor`, not
    `operator`: it changes nothing, and its only outcome is a proposal an editor
    could open anyway.
- [x] **Phase 4 · The web on the platform.** ✅ 2026-12-11 (v0.90.0). `/api/v1`, the `dtk ui` frontend across
  projects, proposals in the editor, the audit view, the tune cockpit mounted under
  `/tune/…`, and the browser identity per open question 1. Shipped as five PRs; each
  leaves `/mcp`, `/health`, `dtk ui` and `dtk mcp` unchanged:
  - [x] **4a · `/api/v1`, read-only.** `GET`-only JSON routes with the project in the
    path, each calling the control-layer query its MCP read tool calls (parity is
    test-locked), plus the metric's YAML `source` + digest and the HTML `report`, and
    the jobs with `--enable-writes`. Same bearer, identity logged per request,
    bounded by `--tool-timeout`, strict query strings, typed error statuses. One JSON
    contract (ISO-8601), not the cockpit's ms-epoch rows: the web adapts to it.
  - [x] **4b · The web app, read side.** `dtk serve` serves the `dtk ui` frontend
    (the same committed bundle, CI-checked) at `/ui/{project}` over `/api/v1`: a
    project switcher (navigation, one page per project), the overview and detail,
    the label-free headline, the window in `?window=`. Read-only: the write
    callbacks are optional, so the platform page omits their buttons and `dtk ui`
    keeps them. The seamless refresh below did not fit and gets its own PR (4b·2).
  - [x] **4b·2 · Seamless refresh at scale.** ✅ 2026-12-10 (v0.83.0). Built as an
    opt-in server-side cache, `dtk serve --overview-refresh N`:
    - **What it keeps.** The server keeps every metric's status row per window. A
      background thread per project refreshes them.
    - **What a pass rebuilds.** One `GROUP BY` over `_dtk_tasks` per pass tells which
      metrics ran since. Only those rows are rebuilt, plus rows older than 5 minutes.
    - **What the page receives.** It gets the whole table in one request
      (`GET …/overview`), then only the rows whose content changed (`?since=<cursor>`).
    - **Why polling.** It is plain polling rather than SSE / WebSocket, because it
      survives any gateway and replica.
    - **Grouping.** The overview already groups by `metrics/` folder and filters by
      tag in the shared bundle. Lineage-family grouping waits for real use.
  - [x] **4c · Writes from the web.** ✅ 2026-12-11 (v0.84.0–v0.88.0). `/api/v1` gains `POST` routes over the same
    write paths the MCP write tools use (roles, two-step tokens, audit), so the
    editor's Save becomes "open proposal", the pipeline panel starts jobs, and an
    audit view reads `_dtk_audit_log`. Only with `--enable-writes`. Split in two:
    - [x] **4c·1 · The routes.** ✅ 2026-12-10 (v0.84.0).
      - **The routes.** Each write tool is a `POST` that calls the same
        `write_tools` function as the person in the identity header (`via=api`).
      - **The bodies.** JSON, strict.
      - **The CSRF guard.** A browser proxy adds the bearer to every request, so a
        cross-site form could post through it. A `POST` therefore needs
        `Content-Type: application/json`, and an `Origin` naming another host is
        refused.
      - **The reads.** `config-source` (the store's text and `base_digest`),
        `proposals` and `audit` (operator) are `GET`s.
    - [x] **4c·2a · The page's pipeline side.** ✅ 2026-12-10 (v0.85.0). The boot payload
      carries `writes: {role, config_writes}`. By role the page shows:
      - the Run pipeline panel and jobs (editor; the alert step only from operator);
      - Unlock (operator);
      - Clean stale (admin, preview → confirm).

      Adapters in `api.ts` map the local callbacks to the 4c·1 routes. Stop, tune and
      autotune stay local-only.
    - [x] **4c·2b · The page's config side.** ✅ 2026-12-11 (v0.88.0).
      - The editor (editor role, with `--config-writes`) reads `config-source`, saves
        through `metrics/{m}/proposals` / `proposals` with its digest, and labels
        itself by mode (`Propose change` in `pr`). `form_meta` is in the boot payload
        only when config writes are on.
      - The Builder's tab sync and the OSI tab use `POST …/drafts/parse`,
        `…/drafts/osi-inspect` and `…/drafts/osi-import`: editor role, no audit row,
        a bad draft is a 400.
      - Delete (admin) uses the two-step routes.
      - `stop_job` is a write tool and `POST …/jobs/{id}/stop`: the starter as an
        editor, anyone else as an operator. A job on another replica is a 409.
      - An Audit tab over `…/audit` for operators.
  - [x] **4d · The tune cockpit under `/tune/<project>/<metric>`.** ✅ 2026-12-11
    (v0.89.0). In-process and lock-free: `serve/tune_web.py` builds the `dtk tune`
    payload over the served state and renders the same `tune.js`.
    - Apply → `POST …/metrics/{m}/tune/apply` → `propose_tuned_config` (editor):
      `proposals.plan_tuned`, the pure `merge_tuned_config` against the store's
      current text (shared with the autotune proposal).
    - Save incidents → `…/tune/labels` → `save_incident_labels`.
    - Without the role or `--config-writes` the page is a preview with a note.
    - Run autotune → `…/tune/autotune` starts `run_autotune` over the shown window and
      answers with a `poll_url`; the cockpit polls `GET …/tune/autotune/{job}`, whose
      done answer is `tuning.payload.reseed_from_advisory` (the localhost `/autotune`
      shape), then re-seeds the knobs.
  - [x] **4e · The browser identity.** ✅ 2026-12-11 (v0.90.0). Open question 1 settled
    on the proxy's shape: `--identity-jwt-header` + `--identity-jwks-url` +
    `--identity-audience` (+ `--identity-issuer`, `--identity-claim`). The gate
    (`serve/identity.py`, PyJWT) verifies the assertion off the event loop; a valid
    one passes without the bearer and its claim replaces the identity header; an
    invalid one is a 401, never a bearer fallback. No OIDC client in detectkit.
  - **Label-free headline metrics (maintainer, 2026-11-28)** — ✅ in `dtk ui` and the
    MCP status tools (`control/health.py`); the platform's own web inherits them. Today's overview and the
    tune cockpit's HUD lead with recall / false-alert rate / reviewed. Those numbers
    need incident labels, which production monitoring with many indicators almost
    never has. So the screens are built well, but for the rare case, and in
    production their headline numbers say nothing. The headline numbers must
    become label-free:
    - alerts a week (actual, and replayed for a proposed config);
    - the share of time spent in an alert;
    - the longest quiet stretch;
    - freshness / lag;
    - stale detector generations;
    - the backtest of RFC 0003 phase 3.

    Quality-with-labels stays as a secondary view when labels exist.
  - **Seamless refresh at scale** (shipped as 4b·2 above). The server keeps a per-metric summary updated
    incrementally after each run. The page renders the last known state at once and
    then receives only what changed, so charts are never empty and a refresh never
    reloads metric by metric. The overview groups and filters by tags and layers.
- [ ] **Phase 5 · (later) Own runs**, only if open question 2 says so.

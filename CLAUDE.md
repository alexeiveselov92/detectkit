# detectkit — contributor & AI-assistant guide

**detectkit** is a Python library + CLI (`dtk`) for monitoring time-series
metrics with anomaly detection and multi-channel alerting. It is dbt-like:
metrics are YAML + SQL run through a `load → detect → alert` pipeline.
numpy-first (no pandas in core logic), ClickHouse / PostgreSQL / MySQL / MariaDB / DuckDB backends + Snowflake / BigQuery (source-only hybrid sources), Python 3.10+.

> **Using detectkit, not hacking on it?** See the [README](README.md), the
> [docs](docs/), and `dtk init-claude` (which sets up assistant context inside
> *your own* project).

## Working context lives in `.claude/rules/`

The detailed dev context is kept as focused rules (the single source — also
rendered on the docs site under **For developers**). Read the relevant one:

| If you're working on… | Read |
|---|---|
| Pipeline, module map, database layer, internal `_dtk_*` tables, detectors, alerting, design decisions | [.claude/rules/architecture.md](.claude/rules/architecture.md) |
| Dev setup, running tests, lint/format/types, conventions, adding a detector or channel, release checklist | [.claude/rules/contributing.md](.claude/rules/contributing.md) |

## Session cycle & where context lives

Commands: **`/start`** at the beginning of a session and **`/close`** at the end. Without
`/start`, read `STATE.md` yourself before any work.

| Kind | Files | Rule |
|---|---|---|
| **Rewritten state** | [STATE.md](STATE.md) | One screen about the present: where we are, active workstreams, the next step, what the author must do. `/close` rewrites it entirely; never append. 150 lines max. |
| **Additive, made for grep** | [docs/context/DECISIONS.md](docs/context/DECISIONS.md) (newest at the bottom, `## YYYY-MM-DD · title`), `CHANGELOG.md` (Keep a Changelog), GitHub issues | Only grow. Never read in full: grep by keyword. |
| **Living design** | [docs/rfcs/](docs/rfcs/README.md), one per multi-session feature | Edited while in progress, frozen once shipped. The outcome then moves into `.claude/rules/architecture.md` and `docs/`. |
| **Living reference** | `.claude/rules/*.md`, `docs/`, this file | Kept true and edited in place. |
| **Private** | `../detectkit-private/` (a private GitHub repo cloned next to this one) | Real production cases (`cases/C-NNN-*.md`), environments, `STATE.private.md`, `DECISIONS.private.md`, the leak denylist. |

**No company specifics in this repo. It is public.** Real production cases are welcome
and important to the work, but they are filed in `../detectkit-private/cases/`. Here
they appear only as `Case C-NNN` with a generic description and a **synthetic** series
of the same shape. This applies to RFCs, tests, fixtures, CHANGELOG, issues, PR bodies
and commit messages. Never write a real metric, project, host or company name, business
numbers, or a data dump. `/close` runs `../detectkit-private/scripts/check-leaks.sh`.

**No context outside the repositories.** Decisions, plans, state and findings are
written to files here or in the private repo and pushed. Assistant memory is
machine-local, so it holds only machine-specific setup.

## Working with the author

- The author writes in Russian. Reply in Russian. Everything written to the repos is
  in English.
- **"кати" / "ship it"** means all the way to prod: push, open the PR, wait for green CI,
  merge, then push the `vX.Y.Z` tag (the tag push *is* the PyPI release). Don't ask again
  at the merge or the tag. The only gate is green CI before the tag, because `publish.yml`
  has no test gate and a bad version can't be re-uploaded.
- Delegate mechanical work (recon sweeps, well-specified leaf code, docs, verifiers) to
  subagents on lower-power models. Keep design, contracts, integration and final review
  at the session model. Workflows need the author's approval, and fan-out verifiers must
  not run on the session model.
- Every session ends with something visible: a merged PR, a release, an RFC, numbers.

## Dev gotchas

- **CI is the gate, not local `pre-commit`.** CI runs `pytest -m "not integration"`,
  `ruff check detectkit`, `black --check detectkit` and a non-blocking `mypy`, all scoped
  to `detectkit/`. The local pre-commit pins are stale: ruff `UP038`/`E721`, black churn
  on `tests/`, and mypy crashes on numpy stubs. Don't chase that noise or let its
  auto-fixes sweep unrelated files.
- **`website/src/content/docs/` is generated** by `website/scripts/sync-docs.mjs` and
  gitignored. Edit `docs/`, `.claude/rules/` and `CHANGELOG.md` instead. A **new docs
  page** must be registered in both the `sync-docs.mjs` page list **and** the
  `website/astro.config.mjs` sidebar, or it silently never publishes. Files outside that
  list (`STATE.md`, `docs/context/`, `docs/rfcs/`) are not published.
- **Release = push the `vX.Y.Z` tag** on synced `main` after green CI. Merging a version
  bump publishes nothing. Verify with `curl -s https://pypi.org/pypi/detectkit/json`.

## Quick reference

- **Tests:** `python3 -m pytest tests/unit` — **lint/format/types:** `pre-commit run --all-files`
- `__version__` lives in `detectkit/__init__.py`; **`CHANGELOG.md` is authoritative** for behavior changes.
- **Automation contract:** `dtk run`/`autotune`/`clean` exit non-zero on failure
  (0 success / 1 failure — including a selector matching nothing / 2 usage error);
  a metric-level **`enabled: false`** skips the whole pipeline for that metric
  (`dtk run` **and** `dtk autotune`; gate in the runner, not in discovery — so
  `tune`/`ui`/`mcp` still open it and `clean --orphaned-metrics` still sees it as
  defined) — visible as an `echo_noop` line + a `skipped` `--json` entry, never
  non-zero exit;
  `dtk run --json` emits one machine-readable summary on stdout (`schema_version: 1`,
  human logs move to stderr) — schedulers/CI gate on these. The generic webhook
  channel takes `format: attachments|json|alertmanager` (versioned event schema /
  Alertmanager receiver payload v4 whose trigger↔resolve fingerprints pair —
  direction is an annotation, never a label) plus an HMAC-SHA256 `secret`
  (`X-Detectkit-Signature-256` over the raw body). **MariaDB** is a first-class
  backend through the MySQL manager (vendor sniff at connect → `VALUES()` upsert
  fallback; `type: mariadb` profile alias; in the integration test matrix).
- **Channels wave 1:** `discord` (status-colored embed; the verbose tail is an
  inline field grid — Discord has no fold), `teams` (Power Automate Workflows +
  Adaptive Cards 1.4 — the retired O365-connector path is dead; posts under the
  flow's identity, so no branding and mentions never ping), `googlechat`
  (Cards v2; only `<users/all>`/`<users/USER_ID>` tokens in top-level text
  ping), `ntfy` (JSON publish; per-kind priority, tag emoji as the status cue)
  are first-class channel types; Rocket.Chat rides the generic `webhook`
  channel (its script-less incoming webhook takes the Slack-style attachments
  payload — documented recipe). All render from the shared `build_context`
  seam in the uniform `description → Rule → Value/Expected → links → tail`
  order.
- **Control layer:** `detectkit/control/` is the one seam behind every read and
  mutation of the interactive tools — `dtk ui` and `dtk mcp` are thin *doors*
  over it (RFC 0001 phase 1; the hosted `dtk serve` will be a third). A
  `ProjectHandle` per project (config, in-scope metrics, state manager, lock,
  `on_action` audit seam); `queries.py` (agent-facing JSON + cockpit reads);
  `actions.py` (every mutation takes an `Actor`; jobs spawn the real CLI); a typed
  `ControlError` family with per-kind `http_status`. The pipeline never imports it.
  New interactive behavior goes here, not into a door.
- **Hosted platform:** `dtk serve` (extra `[serve]` = `mcp` + `uvicorn`; image
  `ghcr.io/alexeiveselov92/detectkit`, built at each tag by `image.yml`) — RFC 0001
  phase 2: `list_projects` + the 13 read tools (optional `project` arg) over
  **stateless** Streamable HTTP at `/mcp` (phase 4a adds the same reads as
  `GET`-only JSON at `/api/v1/projects/{p}/…`, `serve/api_v1.py`, + `…/source` /
  `…/report`, behind the same bearer; phase 4b serves the `dtk ui` bundle read-only
  at `/ui/{p}` over that API, `serve/web.py`), several projects (`ProjectRegistry`),
  bearer from env-only `DTK_SERVE_MCP_TOKEN`, identity from `--identity-header`
  (logged per call), each call bounded by `--tool-timeout`, `/health` unauthed and
  DB-free, local DuckDB state refused. Read-only by default; `--enable-writes`
  (phase 3a) adds `run_pipeline` / `get_job` / `list_jobs` / `preview_unlock`→`unlock`
  / `preview_clean`→`clean` — real `dtk` subprocess jobs persisted to `_dtk_jobs`,
  every call in `_dtk_audit_log`, cumulative roles from `DTK_SERVE_EDITORS` /
  `_OPERATORS` / `_ADMINS` (no identity ⇒ read-only), signed two-step tokens for
  destructive actions. Platform tables are created only by that path, never by
  `ensure_tables()`. `--config-writes pr|local` (phase 3b) adds config proposals —
  `get_metric_source` (digest) → `propose_metric_change` / `_create` /
  `preview_delete_metric`→`propose_metric_delete`, validated first; in `pr` mode a
  bot (env-only `DTK_SERVE_GIT_TOKEN`) opens a branch + commit + PR via the GitHub
  REST API only (`serve/forge.py`, no clone, stateless), naming the requester;
  `local` writes in place with the `.history/` archive. Runs never use an unmerged
  proposal. Phase 3c: `preview_suppress_alerts`→`suppress_alerts` (operator; a
  verified comment-preserving `suppress_until` text edit, `control/yaml_patch.py`)
  and `save_incident_labels` (any identified person; a new versioned labels file).
  Phase 3d: `run_autotune` (editor) — an advisory autotune job (a
  `python -m detectkit.control.advise` subprocess, read-only, persists nothing,
  outside the pipeline-job gate, one per project) whose winner lands in
  `_dtk_jobs.result_json`; `get_job` adds the merged-YAML `proposal`, and
  `propose_autotune_result(job_id)` submits it.
- **MCP server:** `dtk mcp` (extra `[mcp]`, SDK pinned `>=1.27,<2`) — a
  strictly read-only MCP stdio server over `_dtk_*` (13 tools: list/get
  metric+status, bounded query_datapoints/detections, replay_alerts via the
  pure replay seam, autotune history, incidents, server info). Read-only is
  enforced: `create_manager(ensure_locations=False)`, no `ensure_tables`, no
  write paths; startup `--select` scopes tool access; isolated like
  `semantic/` (pipeline never imports it). **GitHub Action:** root
  `action.yml` (composite) — PyPI install + `dtk run` with the 0/1/2
  exit-code contract as job outcome + the `--json` summary as an output;
  example in `examples/action-smoke/`.
- **Metric lineage** (RFC 0002 phase 1): `lineage: {measure, slice}` /
  `{ratio}` declares what a metric counts. Metrics sharing a measure form a family
  (the total, its slices, its ratios), moving together by construction. It is
  metadata, never in any id. Project load refuses duplicate definitions and
  two-spelling slice keys; `lineage: required` (project) refuses a metric without the
  block. `dtk lineage` validates the whole project. The 11th read tool,
  `get_related_metrics`, returns the family plus same-source-table metrics (sqlglot;
  a table most metrics read, such as a calendar grid, doesn't count). Phase 2:
  `list_anomaly_events` / `get_anomaly_event` (`control/events.py`): per-metric
  episodes (the alert quorum, one gap bridged; plus no-data streaks) joined into
  events ONLY along lineage / same-source edges; time overlap alone never merges
  (the correlation audit), it's listed as `also_anomalous`. Listed only when a member
  alerted unless `include_unalerted`. The per-metric report in `dtk ui` / `dtk serve`
  lists the events the metric shared with others (`dtk run --report` doesn't).
  `correlation.scope_tags` (project) splits the project into scopes: same-source
  relations, shared dimensions and `also_anomalous` stay within a scope; lineage
  crosses them; unset = one scope, as before.
  Phase 3a: `dtk correlate` learns co-anomaly links (alert-like episodes, circular-shift
  null, ≥ 5 episodes / p < 0.01 / lift ≥ 2, never inside a lineage family or across
  scopes) into `_dtk_metric_links` (created only by that command, replaced each run);
  `get_related_metrics.learned` shows them; they join events as `co_anomaly` only under
  `correlation.learned_links: true`.
  Phase 3b: `dtk lineage check` (the `dtk lineage` group's gate) adds the read-only
  "looks derived" lint over stored series (undeclared same-scope same-interval pairs:
  contained ≥ 99 % with a stable share, or seasonal residuals correlating ≥ 0.95; exit 1
  on a flag); `correlation.independent: [[a, b]]` confirms a pair unrelated;
  `get_related_metrics.looks_derived` shows the flags for one metric.
  Phase 4a: `correlation.alert_grouping` (opt-in) folds the alerts of one lineage
  family firing in the same `dtk run` into one message per channel, led by the total
  ("Also alerting"); the decision, ids and replay are untouched, state is stamped at the
  end-of-run flush (`detectkit/alerting/grouping/`); metric-level `alert_grouping: false`
  opts out. Phase 4b (incident state across runs) is next.
- **Hybrid mode:** `source_profile` (metric → project → unset) runs a
  metric's **load** SQL against a different profile's database while all
  `_dtk_*` state stays in the state profile (`--profile`/`default_profile`,
  meaning unchanged) — the warehouse unlock. Lazy one-connection-per-source
  pool on the TaskManager (failures cached; closed at run end);
  `SourceDatabaseError` distinguishes source-down from state-down in error
  alerts; `dtk run` fail-fast validates resolved names (typo → exit 1, no
  paging); autotune/tune/ui/clean/unlock are state-only and untouched.
- **DuckDB** is a first-class backend (`type: duckdb`, profile takes `path` —
  or `:memory:`, tests-only — + optional `read_only`; duckdb **>= 1.1**, the
  alert step's `IN`-list query needs it): an in-process single-file DB behind
  a small DB-API adapter (`%(name)s → $name` translation, lazy transactions)
  over the shared SQL manager, PostgreSQL-shaped version-aware `ON CONFLICT`
  upsert. The file is held read-write by **one process at a time** — `dtk ui`
  open + a spawned `dtk run` on the same file conflict (run-then-look). Real
  engine runs in the unit suite, no Docker. **MotherDuck** rides the same
  `type: duckdb` (no new type/extra): a `path: "md:<database>"` attaches
  DuckDB's cloud service through the same client (the `motherduck` extension
  autoloads on first `md:` use — first connect downloads it, needs network),
  authed by an optional env-interpolated `motherduck_token` field (sent as the
  connect config; unset → the extension's own `motherduck_token` env var; an
  explicit `settings.motherduck_token` wins). It stays a **full state-capable**
  backend (same SQL/upsert; `_dtk_*` can live there; also a hybrid source). Two
  `md:`-only asymmetries: it's a **served** database, so the single-writer /
  run-then-look caveat is **local-files-only** (`dtk ui` + a spawned `dtk run`
  coexist), and it has no `read_only=True` attach, so `read_only` is a
  local-files-only knob (the MCP strict probe skips the forced read-only for
  `md:`).
- **Snowflake** (`type: snowflake`, extra `[snowflake]`) is a **source-only**
  backend behind a minimal `SourceDatabaseManager` seam (`database/source_manager.py`
  — `execute_query` + `close`; `BaseDatabaseManager` subclasses it so full
  backends double as sources). Valid **only** as a metric/project
  `source_profile` (hybrid mode: its load SQL runs on Snowflake, all `_dtk_*`
  state stays in a full state backend); `ProfileConfig.STATE_TYPES` vs
  `SOURCE_ONLY_TYPES` split (`{snowflake, bigquery}`) — `create_manager()`
  refuses it as state, the pool builds it via `create_source_manager()`.
  `SnowflakeSourceManager` (`snowflake_manager.py`): eager connect, key-pair
  (recommended) or password auth, session `TIMEZONE` pinned UTC (`settings`
  override wins), all-uppercase result columns folded to lowercase for the loader.
- **BigQuery** (`type: bigquery`, extra `[bigquery]`) is the **second**
  source-only backend on that same `SourceDatabaseManager` seam — valid **only**
  as a metric/project `source_profile` (hybrid mode: load SQL runs on BigQuery,
  all `_dtk_*` state stays in a full state backend), `create_manager()` refuses
  it as state, the pool builds it via `create_source_manager()`.
  `BigQuerySourceManager` (`bigquery_manager.py`): eager connect via a free
  `SELECT 1` probe (0 bytes on on-demand billing → fails fast on a bad
  `project` / credentials / `settings` typo; retries are bounded — probe 30s,
  load queries 120s/600s — so an unreachable endpoint can't stall the run on
  the client library's 10+-minute connection-error retry defaults); auth is a
  `credentials_json_path` service-account key or **Application Default
  Credentials** (a plain-`http://` `api_endpoint` without a key file — the
  emulator path — uses anonymous credentials; `https://` endpoint overrides
  authenticate normally);
  `dataset` → the job's `default_dataset`, `settings` apply to each query's
  `QueryJobConfig` (a non-`QueryJobConfig` key is rejected at the probe);
  `TIMESTAMP` results are tz-aware UTC (loader converts) and there is **no**
  column folding (aliases keep case). Source-only for billing: on-demand queries
  bill a **10 MiB minimum** of bytes processed per referenced table, so keep
  state in a cheap local DB and cap scans with `settings: {maximum_bytes_billed: …}`.
- User-facing docs are in `docs/`. The context that `dtk init-claude` ships to
  users lives in `detectkit/cli/assets/claude/` — **keep both in sync on every
  release** (see the contributing rule's release checklist).
- Keep the library **detector-agnostic** (new statistical detectors reuse
  `WindowedStatDetector`; the prediction-based `autoreg` is the one documented
  exception — its own `BaseDetector` subclass) and use the **generic** database
  manager (`insert_batch(table_name=...)`, never hardcoded per-table logic).
  Seasonality has two template modes. `multiplier` is the default. `baseline`
  (`_baseline.py`, RFC 0003) is a level plus additive same-key profiles over
  `seasonality_lookback`, with stats on residuals; it is added together with
  `transform: log|sqrt`. Both are opt-in and change no existing `detector_id`.
  Never add a separate "seasonal" detector type.
- **Autotune engines:** `search` (the grid + CV, the default) and `profile` (RFC 0003:
  label-free keys → `mad` baseline-mode / `autoreg` → a threshold calibrated to an
  excess-alert budget); dispatched in `run_autotune_engine` by `TuneSettings.engine`.
- **Auto-tuning** lives in `detectkit/autotune/` (the `dtk autotune` command,
  separate from load/detect/alert), records each run in the `_dtk_autotune_runs`
  internal table, and ships a `dtk-autotune` skill + `autotune.md` rule — keep
  those in sync on release.
- **Reporting** lives in `detectkit/reporting/` (`dtk run --report` /
  `dtk autotune --report`): it reads the `_dtk_*` tables and **replays alerts**
  into one self-contained HTML report per metric, sharing a framework-free JS
  rendering core with the website landing demo. The committed
  `assets/report.js` bundle ships in the wheel — regenerate it (and keep it in
  sync on release) when the report renderer TS changes. The website
  **playground** (`/playground/`) is a **literal instance of the `dtk tune`
  cockpit renderer** fed a *synthetic* metric (the three server hooks nulled = the
  `--no-serve` shape) via a small `playground/` adapter — not a separate demo — so
  it evolves with the product; a `website` CI job runs the parity checks + all
  committed bundles (`build:bundles`) and fails on any stale bundle, so it can't
  drift.
- **Manual tuning** lives in `detectkit/tuning/` (the `dtk tune` command): the
  human-in-the-loop sibling of `dtk autotune`. It serves an interactive view of a
  metric's real series (recomputing the band live via the **same** TS detector
  port as the landing playground) and, on **Apply**, writes the chosen config
  back into the metric YAML — validating first, archiving the previous version to
  `metrics/.history/<metric>/`, then re-emitting in place. Write-back **merges**:
  it rewrites only the detector(s) you tuned and preserves every other detector
  (a `manual_bounds` floor, a `prophet`/`timesfm` detector, another windowed one)
  **verbatim** — a metric with several detectors gets a **Tuning detector** picker
  to choose which to tune, and a `min_detectors>=2` alert is never silently broken
  by a retune (the earlier bug). The archived `.history/` copies are **excluded
  from metric discovery** (`discover_metric_files`), so a tuned metric no longer
  collides with its own snapshots as a "duplicate metric name". The whole screen is a
  **chart-first cockpit**: ONE mode-driven chart (the windshield) fills the view,
  the live **metrics ride pinned in a HUD over the chart** (the speedometer —
  always in view), and every control lives in an **always-visible side rail**
  beside the chart with its own scroll. The rail is **mode-aware** — it shows only
  the current mode's panel (detector knobs + effective config + Apply in **Tune**,
  verdict actions in **Review**, capture tools + incident list + Save in **Label**,
  the search button + winner/decision-log in **Autotune**)
  and collapses to give the chart the whole width — but the controls that aren't
  detector-specific stay visible in **every** mode (the **Points shown** data
  window, the alert rule — **direction** + **consecutive anomalies** + the
  fraction pair **anomaly window / min share** (off below 2 points = legacy
  consecutive-only; the worker OR-merges its fires with the consecutive rule's,
  pipeline semantics) — and the **y = 0** toggle). A **mode switch** picks which layers lead / dim / hide and
  which interactions are armed — **Tune** (band leads), **Review** (confirm the
  fired alerts: click a marker to cycle un-reviewed → valid (green) → false alarm
  (slate); **confirming an alert valid IS marking an incident** — the confirmed
  streak becomes a first-class **ground-truth incident** that shows in the
  Marked-incidents list as a "✓ confirmed alert" row, counts toward recall/FDR, and
  is written on Save, so a clean metric is validated in a few clicks without
  hand-drawing spans), **Label** (band hides,
  incidents editable; **Lasso anomalies** loops a cloud of anomaly dots into
  per-streak incident spans, **Threshold capture** grabs every span past a line),
  and **Autotune** (runs the **real** `dtk autotune` engine **server-side** over the
  **window the cockpit is showing** — the page posts its current **Points shown**
  trim window so the engine tunes on exactly the series the user sees and scores, not
  the full history — via a repeatable `POST /autotune`, using the marked incidents
  as ground truth, then **re-seeds every knob** with the winner + renders the
  decision log; the band leads like Tune). The run also **streams a structured
  run-log to the terminal** (cyan banner → `LABELS → SEASONALITY → … → RESULT`
  blocks via the same `StageLogRenderer` `dtk autotune` uses, matching `dtk run`'s
  format; the per-candidate "falls back to global" warning flood is quieted during
  the search). Autotune-in-tune is **advisory** — it
  computes + re-seeds only, persisting **no** run/`__tuned_<id>.yml`/detections (so
  `dtk tune` stays lock-free); the user reviews and **Apply**s, and the next
  `dtk run` is source of truth. The CLI command and the server share one
  `autotune/runner.py` (`autotune_from_data` — cap history → resolve scoring →
  ground truth → settings → `run_autotune_engine`), and the result re-seeds via the
  same `payload.seed_detector_params` the controls were first seeded from.
  The incident list, the live metrics and Save share **one** ground-truth set —
  hand-marked spans **plus** confirmed-valid alerts (derived from the stored
  verdict, not the current fire, so a confirmed incident stays scored — as a recall
  *miss* — even if the detector no longer fires there), deduped by overlap.
  **Deleting** a hand-marked incident (chart ✕ / Delete key **or** the list ✕)
  **retracts any confirmed-valid verdict it overlapped** (`retractConfirmationFor`,
  mirroring `unconfirmAlert`), so the span is fully removed instead of the hidden
  verdict **resurfacing** as a "✓ confirmed alert" row — the two delete paths stay in
  lockstep (the chart threads the removed span via `onIncidentsChange(incidents,
  removed)`); explicit `false` verdicts and non-overlapping confirmed alerts are left
  alone.
  Watch live **catch-rate (recall)** / **false-alert rate (FDR)** / **reviewed**
  metrics — matched on each alert's anomaly **streak span**, not just the fire
  instant — as you tune; an optional **false-alert budget** (`false_alert_budget`,
  a fraction in `(0, 1]`, on the **metric** then **project**, default `0.5`) gently
  flags the false-alert chip when the FDR exceeds it (tuning-only — labeling stays
  optional and it never touches the pipeline).
  **Save incidents** writes versioned `incidents/<metric>/*.yml` (the same store
  `dtk autotune` reads, including the painted `capture_windows` and per-alert
  `alert_reviews` metadata; confirmed alerts are written as incidents too) via a
  `POST /labels` endpoint, reusing `autotune/labels.py`. Seeded incidents from that
  store **anchor the (budget-sized) loaded window** — it ends just past the latest
  incident rather than at the last datapoint, so they render/score without an old
  outlier dragging the whole history in. A **y = 0 reference line** toggle is shared with
  `dtk run --report`. Committed bundle `assets/tune.js` (built by
  `website/scripts/gen-tune-bundle.mjs`) ships in the wheel — regenerate it when
  the renderer TS changes. Takes no pipeline lock. `dtk init-claude` ships a
  `dtk-tune` skill (the hands-on entry point for the user's assistant — the
  cockpit umbrella, with autotune built in) — keep it in sync on release.
- **Project UI** lives in `detectkit/ui/` (the `dtk ui` command): a
  project-wide localhost cockpit — an overview of every metric's alert
  frequency/freshness (replayed via the same seam as `dtk run --report`;
  label-free headline: a per-metric `health` status — alerting / noisy / stale /
  ok / quiet — plus alerts a week and time in alert, from `control/health.py` via
  replay `track_resolution`; quality chips are secondary, only when
  `incidents/` labels exist) plus a pipeline panel that
  drives `dtk run` / `dtk autotune` / `dtk unlock` / `dtk clean` as real
  subprocesses and launches `dtk tune` per metric — a per-metric **Clean
  stale** action on the detail overlay prunes superseded detector generations
  (read-only `GET /api/clean-preview/<name>` dry-run counts → confirm strip →
  `POST /api/clean` spawning the real `dtk clean --select <metric> --execute`
  as a `clean` pipeline job; the overview row's `stale_detectors` count shows
  an amber `N stale` chip, `null`/no-chip when the config's ids can't be
  derived, so an underivable config is never presented as all-stale) — and
  **metric management**: create / edit /
  delete metric YAMLs from a browser editor (`control/metric_files.py`, the
  mutation seam) with validate-before-write (full `MetricConfig` + deep
  detector-params), a verbatim archive to `metrics/.history/<metric>/` before
  every overwrite/delete (same discovery-excluded archive as `dtk tune`), a
  name-echo confirmation on delete, and a refusal while a tune session for
  that metric runs. The editor is two tabs over one draft: a **Builder** form
  (modeled fields — including the hybrid `source_profile` picker and the
  alerting `suppress_until` / `timezone` / `links` / `cooldown_reset_on_recovery`
  controls — + verbatim passthrough of everything unmodeled, listed as
  "Preserved fields"; a highlighted SQL pane; a "From OSI" sub-tab compiling
  via the same path as `dtk osi import`; Builder saves re-emit the YAML,
  dropping comments — the archive keeps the old file) and the raw **YAML**
  tab (verbatim writes, for experts); after a create, a next-steps strip runs
  `dtk run --steps load,detect` (no alert step) and then opens the tune
  cockpit. Takes no pipeline lock; the CRUD routes never touch the
  database (orphaned `_dtk_*` rows wait for `dtk clean`). Committed bundle
  `assets/ui.js` (built by
  `website/scripts/gen-ui-bundle.mjs`) ships in the wheel — keep it and the
  docs in sync on release.
- **OSI interop** lives in `detectkit/semantic/` (the `dtk osi import` /
  `export` / `compile` commands): an **isolated, additive** bridge to
  [Open Semantic Interchange](https://github.com/open-semantic-interchange/OSI) —
  the pipeline never imports it, so it can't affect a running project. OSI is an
  *interchange* format (define a KPI once, consume in BI + AI), not an execution
  engine, so detectkit converts at the edges rather than running OSI live:
  `import` scaffolds a **normal native metric** from an OSI model metric
  (`--target clickhouse` compiles from `dataset.source` via **sqlglot**;
  `--target cube` emits a Cube SQL-API `MEASURE(...)` query for dashboard
  number-parity), compiling only provably per-bucket-additive measures and
  hard-refusing the rest; `export` publishes metrics back as an OSI fragment with
  a lossless snapshot of the config in `custom_extensions[detectkit]` (a **one-way
  carrier** — `import` doesn't reconstruct from it; the metric YAML stays source of
  truth). OSI adoption is early, so the broadly-useful piece today is the
  metric-level `ai_context` (`{instructions, synonyms, examples}`, mirroring OSI) —
  descriptive grounding usable on any metric with no OSI model: opt-in
  `{synonyms}`/`{synonyms_line}` alert vars (no
  default-message change) + the tune cockpit payload. sqlglot is the optional
  `[osi]` extra (lazy import). A live runtime `osi_source` binding is deliberately
  deferred. Keep the `dtk osi` docs (cli reference + the OSI guide) in sync on
  release.

Repo: https://github.com/alexeiveselov92/detectkit

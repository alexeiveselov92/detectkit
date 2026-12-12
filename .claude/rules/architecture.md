# Architecture

detectkit is a modular, database-agnostic library for monitoring metrics with
automatic anomaly detection. It is built around a three-stage pipeline —
**load → detect → alert** — driven by a dbt-like CLI (`dtk`) over YAML configs.
Core principles: **numpy-first** (no pandas in core logic; only in optional
helpers), **database-agnostic** (a generic manager interface with ClickHouse,
PostgreSQL, MySQL/MariaDB and DuckDB backends), **idempotent / resumable** (every stage resumes from the
last persisted timestamp), **modular** (small focused files, packages split into
mixins so nothing grows past ~250 lines), and **type-safe** (pydantic configs +
type hints throughout).

## Where the facts live

This file is the always-loaded **core**: the shape, the pipeline, the module map,
idempotency, the design decisions and the cross-cutting contracts. The per-area
facts live in [`areas/`](areas/) and load only when a session touches a matching
path (`paths:` frontmatter), so the context a session pays for grows with what it
works on, not with the project's history.

| Area file | Holds |
|---|---|
| [areas/database.md](areas/database.md) | the generic manager, every backend, the source-only seam (hybrid mode), the `_dtk_*` tables |
| [areas/detection.md](areas/detection.md) | detectors (windowed template, baseline mode, manual bounds, autoreg), `dtk autotune` (search + profile engines) |
| [areas/alerting.md](areas/alerting.md) | the orchestrator (quorum, fraction window, cooldown, recovery, no-data, replay), alert grouping, channels and message rendering |
| [areas/tuning.md](areas/tuning.md) | `dtk tune` (the cockpit, modes, write-back, labels, autotune-in-tune) and the website playground |
| [areas/ui.md](areas/ui.md) | `dtk run --report` and `dtk ui` (overview, health, pipeline jobs, metric management, the Builder) |
| [areas/platform.md](areas/platform.md) | `detectkit/control/`, `dtk mcp`, `dtk serve` (reads, writes, proposals, `/api/v1`, `/ui`), `dtk osi` |
| [areas/lineage.md](areas/lineage.md) | RFC 0002: lineage, related metrics, anomaly events, scopes, learned links, the "looks derived" lint |
| [areas/features.md](areas/features.md) | the per-feature summary that used to sit in CLAUDE.md's Quick reference (channels, platform, lineage, backends, tune, ui, OSI) |

A path-scoped file loads on the first Read/Write/Edit of a matching file. If the work
is about an area but no matching file has been opened yet, **read the area file
before writing code**. New facts go into the area file that covers the code, never
into this core; each file stays under 40 000 characters (`wc -m`), past which only
its start loads.

## Cross-cutting contracts (every area)

- **Default-off, byte-identical.** New behavior is opt-in. Existing configs keep their
  `detector_id` / `alert_config_id` (a new field joins the hash only when set) and
  their alert messages render byte-identically.
- **Isolation.** The pipeline (`orchestration/`, `loaders/`) never imports `control/`,
  `ui/`, `mcp/`, `serve/` or `semantic/`; subprocess-probed tests enforce it.
- **One replay seam.** Every surface that shows alerts reconstructs them through the
  pure `AlertOrchestrator.replay`; `_dtk_alert_states` is state, not an event log.
- **Backend-neutral internal tables.** `InternalTablesManager` emits no
  backend-specific SQL (`test_internal_tables_agnostic.py`); tables outside
  `ensure_tables()` (platform, links) are created only by the path that needs them.
- **Read-only by default.** `dtk mcp` is strictly read-only; `dtk serve` writes only
  behind `--enable-writes` / `--config-writes`.
- **Committed bundles.** A renderer TS change regenerates `report.js` / `tune.js` /
  `ui.js`; the `website` CI job fails on a stale one.
- **Three doc surfaces.** A behavior change updates the dev rules, the agent
  guides (`detectkit/agent/`, served by `dtk mcp`) and `docs/`.

## The pipeline

`dtk run --select <selector>` loads the project, selects metrics, builds the DB
manager, ensures internal tables exist, then runs each metric through the
pipeline. `--steps load,detect,alert` (default: all three) restricts which
stages run. Each stage is idempotent and reads/writes the internal `_dtk_*`
tables described below. `run`/`autotune`/`clean` exit non-zero on any metric
failure (or a matching-nothing selector), so schedulers/CI can gate on the
process exit code; `dtk run --json` additionally emits one machine-readable
run summary on stdout while human logs go to stderr.

A metric-level **`enabled: false`** takes that metric out of the pipeline
entirely (no load/detect/alert, no lock). The gate lives in the **runner**
(`cli/commands/run.py:_run_impl` partitions the selected list right after
`--exclude`; `cli/commands/autotune.py:_tune_one` checks it before
`autotune.enabled`), deliberately **not** in discovery/`select_metrics`: the skip
stays visible (an `echo_noop` line + a `status: "skipped"` entry in `--json`,
never affecting the exit code — a run whose every selected metric is disabled
exits 0), and every command that shares `select_metrics` keeps seeing the metric
— `dtk tune` / `dtk ui` / `dtk mcp` are how you inspect one you just turned off,
and its rows must not read as orphaned to `dtk clean --orphaned-metrics`. The one
DB write a skipped metric still gets is its informational `_dtk_metrics` row
(`_refresh_disabled_registry`), so that table's `enabled` column can't go stale.
Until v0.67.2 the flag was a silent no-op — a disabled metric kept loading,
detecting and alerting while three doc surfaces promised otherwise (issue #162).

- **load** (`detectkit/orchestration/task_manager/_load_step.py` →
  `detectkit/loaders/metric_loader.py`): renders the metric's SQL with Jinja2
  (`dtk_start_time`/`dtk_end_time`/`interval_seconds` injected), executes it,
  extracts seasonality features, **fills gaps** so the series is on a complete
  time grid (missing points become NaN/NULL), and writes `_dtk_datapoints`.
  Resumes from the last datapoint timestamp (or `loading_start_time` on first
  run); batches by `loading_batch_size`; snaps the end to the last complete
  interval boundary. An optional `loading_delay` (metric → project → 0) shifts
  that "now" bound back first, so an interval isn't loaded until the upstream
  source has had time to finish writing it — an explicit `--to` bypasses this
  and is trusted verbatim. In **hybrid mode** (`source_profile`, resolved
  metric → project → unset like `loading_delay`) the load query runs against a
  *different* profile's database while `_dtk_*` state — and every other stage
  and command — stays on the state profile: the `TaskManager` keeps a lazy
  one-connection-per-source-profile pool (shared across metrics, built via
  `profiles_config.create_source_manager(name)` — so a source may be a full
  backend or a source-only type like Snowflake / BigQuery / Trino — closed at
  run end via `close_sources()`; a failed source connection is cached, not
  retried per metric), `_load_step` threads the pooled manager into
  `MetricLoader` as its `db_manager`, and the loader wraps only the source
  `execute_query` in `SourceDatabaseError` (`loaders/errors.py`, message leads
  with `source database (profile '<name>')`) so error alerts distinguish
  source-down from state-down. `dtk run` fail-fast validates every resolved
  name against `profiles.yml` before opening any connection (a typo exits 1
  without paging `error_alerting`); detect/alert-only runs never open source
  connections.
- **detect** (`detectkit/orchestration/task_manager/_detect_step.py`): for each
  configured detector, builds the detector, computes its `detector_id`, resumes
  after the last persisted detection, loads datapoints **plus a historical
  context window** (`get_context_size()`), runs `detect()`, strips the context
  from the persisted rows, and writes `_dtk_detections`. Batches by the
  detector's `batch_size`. On a first-ever detect with no lower bound from
  `--from`, the resume point, or the detector's `start_time`, it falls back to
  the metric's `loading_start_time` (then its first datapoint) so detection
  covers all loaded history instead of short-circuiting as "already up to date".
- **alert** (`detectkit/orchestration/task_manager/_alert_step.py` →
  `detectkit/alerting/orchestrator/`): for each enabled alerting config, finds
  the last complete interval, evaluates no-data → anomaly quorum → recovery, and
  dispatches templated messages to channels. Reads `_dtk_detections` /
  `_dtk_datapoints`, writes alert state to `_dtk_alert_states`.

Failures are caught per metric; a project-level error alert can fire once and
abort the remaining metrics (`detectkit/orchestration/error_dispatch.py`).

## Module map

```
detectkit/
├── cli/                         # Click CLI (dtk)
│   ├── main.py                  # entry point, command wiring
│   ├── commands/                # run, autotune, tune, init, init_claude, test_alert, unlock, clean
│   └── assets/claude/           # the CLAUDE.md block of the deprecated `dtk init-claude`
├── agent/                       # the agent guides + workflows `dtk mcp` serves (RFC 0005)
├── config/                      # pydantic config models
│   ├── project_config.py        # ProjectConfig + paths/tables/timeouts/error_alerting
│   ├── profile.py               # ProfileConfig / ProfilesConfig (+ create_manager)
│   ├── metric_config.py         # MetricConfig, DetectorConfig, AlertConfig, QueryColumnsConfig
│   ├── metric_io.py             # shared metric-YAML seams: nested-form unwrap, safe filename stem,
│   │                            #   collision-safe metrics/.history archive (tune Apply + ui editor)
│   ├── lineage.py               # metric lineage (RFC 0002): LineageConfig, families, check_lineage, structural_relations
│   └── validator.py             # validate_metric_uniqueness / validate_project_metrics (+ check_lineage)
├── core/
│   ├── interval.py              # Interval parser ("10min"/"1h"/"1d"/seconds)
│   └── models.py                # ColumnDefinition, TableModel (DB-agnostic DDL spec)
├── database/
│   ├── source_manager.py        # SourceDatabaseManager ABC (minimal hybrid-source contract: execute_query + close)
│   ├── manager.py               # BaseDatabaseManager (generic, table_name-keyed interface; subclasses SourceDatabaseManager)
│   ├── clickhouse_manager.py    # ClickHouseDatabaseManager
│   ├── _sql_manager.py          # SQLDatabaseManager (shared base for Postgres/MySQL)
│   ├── postgres_manager.py      # PostgresDatabaseManager (psycopg2)
│   ├── mysql_manager.py         # MySQLDatabaseManager (pymysql)
│   ├── sqlite_manager.py        # SQLiteDatabaseManager (stdlib sqlite3, WAL, one `main` db; local-first state shared by dtk ui + dtk run)
│   ├── duckdb_manager.py        # DuckDBDatabaseManager (in-process file DB + DB-API adapter; md: paths = MotherDuck cloud)
│   ├── snowflake_manager.py     # SnowflakeSourceManager (source-only; key-pair/password auth, UTC session, col folding)
│   ├── bigquery_manager.py      # BigQuerySourceManager (source-only; key-file/ADC/anonymous auth, SELECT 1 probe, no col folding)
│   ├── tables.py                # TableModel factories for all _dtk_* tables
│   └── internal_tables/         # InternalTablesManager: per-table mixins over the manager
├── loaders/
│   ├── metric_loader.py         # SQL execution, gap filling, seasonality extraction
│   ├── errors.py                # SourceDatabaseError (hybrid source-vs-state distinction)
│   └── query_template.py        # Jinja2 SQL rendering (StrictUndefined)
├── detectors/
│   ├── base.py                  # BaseDetector, DetectionResult, detector_id hashing
│   ├── factory.py               # DetectorFactory registry
│   ├── seasonality.py           # seasonality mask + JSON parsing
│   └── statistical/
│       ├── _windowed.py         # WindowedStatDetector template (shared pipeline)
│       ├── mad.py / zscore.py / iqr.py   # thin subclasses (stats + interval + severity)
│       ├── manual_bounds.py     # ManualBoundsDetector (stateless thresholds)
│       └── autoreg.py           # AutoregDetector (prediction-based AR(p); own BaseDetector subclass)
├── alerting/
│   ├── orchestrator/            # AlertOrchestrator: decision / cooldown / recovery / dispatch
│   ├── grouping/                # opt-in alert grouping by lineage (RFC 0002 phase 4): plan + run buffer
│   └── channels/                # base + factory + mattermost/slack/telegram/email/webhook
│                                #   + discord/teams/googlechat/ntfy (channels wave 1)
├── orchestration/
│   ├── task_manager/            # TaskManager: run-level lock + _load/_detect/_alert steps
│   └── error_dispatch.py        # project-level error alert (shared by CLI + TaskManager)
├── autotune/                    # `dtk autotune` engine (separate from load/detect/alert)
│   ├── autotuner.py             # AutoTuner facade + run_autotune_engine + alert-window sweep
│   ├── runner.py                # autotune_from_data: cap→scoring→ground-truth→settings→engine (CLI + dtk tune)
│   ├── labels.py / scoring.py / distribution.py / crossval.py   # ground truth, metrics, CV
│   ├── seasonality_search.py / detector_select.py / grid_search.py / window_select.py  # stages
│   ├── axis_spec.py             # per-detector-type AxisSpec: which grid axes apply + floors + max CV context
│   └── result.py / config_emitter.py / settings.py / _types.py / _base.py
├── reporting/                   # self-contained HTML reports (`dtk run/autotune --report`)
│   ├── builder.py               # build_report_payload: reads _dtk_* + replays alerts → JSON
│   ├── html_report.py           # render_report_html: inlines assets/report.js + payload
│   └── assets/report.js         # committed renderer bundle (shared core; ships in the wheel)
├── tuning/                      # `dtk tune` interactive manual tuning (write-back into metric YAML)
│   ├── payload.py               # build_tune_payload: bakes raw series + seeded detector config → JSON
│   ├── html.py                  # render_tune_html: inlines assets/tune.js + payload
│   ├── config_writer.py         # apply_tuned_config: validate → archive to metrics/.history → re-emit in place
│   ├── server.py                # serve_tuner/build_tune_server: localhost write-back (POST /apply, /labels, /autotune)
│   └── assets/tune.js           # committed renderer bundle (shared detector port; ships in the wheel)
├── control/                     # the control layer: every read + every mutation behind one seam (dtk ui / dtk mcp doors)
│   ├── project.py               # ProjectHandle (config, in-scope metrics, state manager, lock, on_action) + read-only load_project
│   ├── registry.py              # ProjectRegistry: several handles by project name (get(None) = the only one) + list_projects
│   ├── roles.py / confirm.py    # RoleBook (env email lists, cumulative roles) / signed two-step confirmation tokens
│   ├── proposals.py             # config changes as proposals: validate → plan (digest) → ConfigStore; LocalStore
│   ├── yaml_patch.py            # verified in-place text edit (suppress_until) keeping comments; safe re-emit fallback
│   ├── queries.py               # agent-facing JSON reads (list_metrics … get_server_info) + cockpit reads (overview, stats, clean_preview …)
│   ├── actions.py               # mutations, each with an Actor: pipeline jobs (spawn the real CLI) + metric-file create/update/delete
│   ├── actor.py / errors.py     # who acted (identity + via) / typed ControlError family (http_status per kind)
│   ├── jobs.py / commands.py    # JobManager: subprocess registry + output pumping / the dtk argv each job runs
│   ├── metric_files.py          # metric YAML create/update/delete: validate → archive to .history → write
│   ├── drafts.py                # project-free editor helpers: validate a draft, OSI inspect/import
│   ├── relations.py / events.py  # structural relations (lineage + shared source tables) / anomaly events on read (RFC 0002)
│   └── overview.py / serialize.py  # build_overview_payload (replay-based stats) / ISO-8601 + numpy→JSON-safe conversion
├── ui/                          # `dtk ui` project-wide monitoring cockpit (a door over control/)
│   ├── server.py                # build_ui_server/serve_ui: routes + token auth → control queries/actions (no pipeline lock)
│   ├── html.py                  # render_ui_html: inlines assets/ui.js + boot payload (mirrors tuning/html.py)
│   └── assets/ui.js             # committed bundle (generated by website/scripts/gen-ui-bundle.mjs)
├── semantic/                    # OSI (Open Semantic Interchange) interop — `dtk osi` (isolated; pipeline never imports it)
│   ├── osi_model.py             # lenient pydantic OSI models + custom_extensions / ai_context helpers
│   ├── query_gen.py             # OSI expr → ClickHouse/Cube series SQL (sqlglot; additive allowlist + hard-refuse)
│   ├── sources.py               # the source tables a metric's SQL reads (sqlglot, Jinja neutralized; RFC 0002)
│   ├── importer.py              # OSI metric → native MetricConfig scaffold (`dtk osi import`)
│   └── exporter.py              # MetricConfig → OSI fragment + custom_extensions[detectkit] (`dtk osi export`)
├── mcp/                         # `dtk mcp` read-only MCP server (isolated; pipeline never imports it)
│   ├── context.py               # project discovery + McpContext (= control's read-only ProjectHandle, session --select scope)
│   ├── tools.py                 # the 15 read-only tools: wrappers over control.queries (ControlError → McpProjectError)
│   └── server.py / errors.py    # FastMCP wiring (lazy `mcp` SDK import) + friendly extra-missing error
├── serve/                       # `dtk serve` hosted platform, RFC 0001 (isolated; pipeline never imports it)
│   ├── settings.py              # ServeSettings: flags + env (bearer from DTK_SERVE_MCP_TOKEN only)
│   ├── projects.py              # open each project read-only into a ProjectRegistry; refuse local DuckDB state
│   ├── mcp_app.py               # stateless FastMCP: list_projects + the 15 read tools (+ project arg), bounded, identity-logged
│   ├── app.py                   # ASGI: /health (no auth, no DB) + the bearer gate in front of /mcp + /api/v1 + /ui
│   ├── api_v1.py                # /api/v1: read-only GET JSON routes over control.queries (phase 4a)
│   ├── web.py                   # /ui/{project}: the dtk ui bundle in platform mode, read-only (phase 4b)
│   ├── platform.py              # --enable-writes: per-project JobManager, _dtk_jobs persistence loop, _dtk_audit_log
│   ├── write_tools.py           # run_pipeline / get_job / list_jobs / preview_unlock→unlock / preview_clean→clean + proposals
│   ├── forge.py                 # GitHubStore: pr-mode ConfigStore over the GitHub REST API (branch → commit → PR, bot PAT)
│   └── server.py / errors.py    # run_serve (Uvicorn) + ServeError / friendly extra-missing error
└── utils/                       # datetime, json (sorted/orjson), env interpolation, stats
```

A root-level **`action.yml`** (composite GitHub Action) wraps the CLI for CI:
installs detectkit from PyPI, runs `dtk run`/`autotune`/`clean` in the given
project dir, preserves the 0/1/2 exit-code contract as the job outcome and
exposes the `dtk run --json` summary as an output. Self-contained example in
`examples/action-smoke/` (DuckDB, series synthesized in SQL) + a smoke
workflow; `uses: alexeiveselov92/detectkit@<tag>` resolves it — the vX.Y.Z
release tags double as action versions.

## Idempotency & locking

Every stage **resumes from the last persisted timestamp**: load from
`max(timestamp)` in `_dtk_datapoints`, detect from `max(timestamp)` in
`_dtk_detections` for that `detector_id` — never reprocessing from scratch
(`get_last_timestamp` / `get_last_datapoint_timestamp` /
`get_last_detection_timestamp`).

A run takes a **pipeline lock** in `_dtk_tasks` (`acquire_lock` →
`release_lock`, `detectkit/database/internal_tables/_tasks.py`). The lock is
**self-healing**: a `running` row older than its `timeout_seconds` is treated as
stale and overridden, so a process killed mid-run (e.g. DB restart) never blocks
future runs. `--force` skips the held-lock check but still takes and releases the
lock (so it also clears a stuck row). `dtk unlock` clears a held lock on demand;
`dtk clean` prunes internal rows orphaned by deleted/renamed metric YAML.

**Metric discovery** (`config/validator.py:discover_metric_files`, the single seam
shared by `validate_project_metrics` and `select_metrics` / tag+name search)
recursively globs `metrics/**/*.{yml,yaml}` but **excludes any hidden path
component** under `metrics/` — chiefly the `metrics/.history/<metric>/` archive
`dtk tune` writes. Those snapshots keep the original `name:`, and since `pathlib`
glob traverses dotdirs (unlike shell globbing) they would otherwise be discovered
as live metrics and fail uniqueness validation with a spurious `Duplicate metric
name` error. Autotune's top-level `<metric>__tuned_<id>.yml` files are not hidden,
so they stay discoverable.

## Key design decisions

1. **Generic database manager** — `BaseDatabaseManager` exposes only universal
   `table_name`-keyed methods; no internal-table logic is hardcoded in it.
   `InternalTablesManager` layers the `_dtk_*` semantics on top.
2. **Custom `Interval` parser** — no pandas; accepts seconds (int) or strings
   like `"10min"`, `"1h"`, `"1d"`, `"30s"`.
3. **JSON seasonality storage** — seasonality components are stored as a single
   JSON column (`seasonality_data`) for schema flexibility.
4. **Dedup via PRIMARY KEY + INSERT IGNORE**, reinforced by `ReplacingMergeTree`
   on the append tables.
5. **Detector identity hashing** — id = `class_name + ALGORITHM_VERSION +
   sorted non-default params`; only `start_time` and `batch_size` are
   execution-level and excluded. Changing a hashed param recomputes detections
   under a new id.
6. **Time-aware recency weighting** — weights are looked up by a point's age on
   the time grid, so NaN gaps don't compress decay and seasonality groups share
   the global recency horizon. Expressed as `half_life` (points or duration
   string); `weight_decay` is a deprecated alias.
7. **`TableModel`-driven DDL** — schemas are declared as `TableModel` /
   `ColumnDefinition` dataclasses and rendered to backend-specific DDL by the
   manager.
8. **Detector-agnostic windowed template** — MAD/Z-Score/IQR share
   `WindowedStatDetector`; a new statistical detector implements only
   `_compute_stats` / `_build_interval` / `_severity` + class defaults. Keep it
   this way.

## Roadmap & known gaps

- **Detection speed** — the windowed detectors run batched and skip the
  stripped context (v0.94.0, see the detection area rule). What remains:
  `AutoregDetector`'s per-point refit (a third of a `search` autotune), the
  per-point `DetectionResult` construction autotune pays for on every candidate,
  and speculative clamp blocks that restart on every flag.
- **Advanced detectors** — Prophet and TimesFM integrations are planned (the
  optional extras are already reserved in `pyproject.toml`).
- **`benchmarks/`** (top-level, dev tooling, not in the wheel) — the
  NAB/Yahoo/synthetic harness (issue #99) scoring F1-best / AUC-PR /
  point-adjusted F1 per detector variant; also hosts the benchmark-local
  spectral-residual implementation kept under a measure-first gate (measured
  weaker than everything on synthetic AND NAB — a documented negative
  result). First full NAB numbers live in `benchmarks/README.md`.
- **DB connection pooling** — each manager holds a single connection; the SQL
  backends use per-statement `executemany`, fine for incremental runs but not
  optimized for very large backfills.
- **Parallel execution** — a `--threads` option to process metrics concurrently.
- **Further performance** — vectorized seasonality extraction, DB connection
  pooling, query-result caching.

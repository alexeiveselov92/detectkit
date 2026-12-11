---
paths:
  - "detectkit/database/**"
  - "detectkit/config/profile.py"
  - "detectkit/loaders/**"
  - "detectkit/orchestration/task_manager/_load_step.py"
  - "detectkit/orchestration/task_manager/_base.py"
  - "tests/unit/test_duckdb*"
  - "tests/unit/test_sql*"
  - "tests/unit/test_snowflake*"
  - "tests/unit/test_bigquery*"
  - "tests/unit/test_hybrid*"
  - "tests/unit/test_internal*"
  - "tests/unit/test_load*"
  - "tests/integration/**"
  - "docs/guides/databases*.md"
  - "docs/guides/hybrid-mode.md"
  - "docs/reference/internal-tables.md"
---

# Architecture — database layer

> Part of the contributor context, split out of the always-loaded core [architecture.md](../architecture.md). Claude Code loads this file when a session touches a matching path (`paths:` above). Facts about this area land **here**, never in the core. Keep it under 40 000 characters (`wc -m`).

## Database layer

`detectkit/database/manager.py` defines `BaseDatabaseManager`, an abstract
interface of **generic** operations keyed by `table_name` — it deliberately does
**not** hardcode logic for any specific `_dtk_*` table:

- `execute_query(query, params)` → list of row dicts
- `create_table(table_name, table_model, if_not_exists)` — DDL from a `TableModel`
- `table_exists(table_name, schema)`
- `insert_batch(table_name, data, conflict_strategy)` — columns as numpy arrays
- `get_last_timestamp(table_name, metric_name, timestamp_column)`
- `upsert_task_status(...)` and `upsert_record(table_name, key_columns, data)`
- `delete_rows(table_name, where_clause, params, sync)` — the one generic delete
  primitive (ClickHouse renders `ALTER TABLE … DELETE`; SQL backends `DELETE FROM`)
- `final_modifier` — dedup-read modifier (`" FINAL"` on ClickHouse, `""` elsewhere)
- `internal_location` / `data_location` properties + `get_full_table_name(...)`

Five backends implement this interface:

- `clickhouse_manager.py` (`ClickHouseDatabaseManager`) — native protocol via
  `clickhouse-driver`. Auto-creates the internal/data databases on connect.
  ClickHouse has no native UPSERT, so `upsert_task_status` / `upsert_record` use
  `ALTER TABLE … DELETE` (with `mutations_sync = 1`) followed by `INSERT`, and
  dedup relies on `ReplacingMergeTree` + `FINAL` reads.
- `_sql_manager.py` (`SQLDatabaseManager`) — shared base for the two standard-SQL
  backends. Owns the DB-API flow once (cursor → dict rows, transactions, numpy →
  driver coercion, DDL rendering with an **enforced PRIMARY KEY** and per-dialect
  type mapping, version-aware upserts). Dialect hooks: `_connect`,
  `_ensure_locations`, `_TYPE_MAP` / `_string_type`, `_build_insert_sql`.
- `postgres_manager.py` (`PostgresDatabaseManager`, psycopg2) — connects to a
  `database` and uses **schemas** (`CREATE SCHEMA IF NOT EXISTS`); dedup via
  `INSERT … ON CONFLICT DO UPDATE` guarded by the version column.
- `mysql_manager.py` (`MySQLDatabaseManager`, pymysql, MySQL 8.0+) — uses
  **databases** (`CREATE DATABASE IF NOT EXISTS`); dedup via `INSERT … ON
  DUPLICATE KEY UPDATE` (row-alias form). PK `String` columns render as
  `VARCHAR(255)` (TEXT can't be PK-indexed). **MariaDB** is supported through
  this same manager: the vendor is sniffed at connect (`SELECT VERSION()`), and
  a detected MariaDB server falls back to the pre-8.0.19 `VALUES()` upsert form
  (the row-alias form is MySQL-only); `type: mariadb` is an identical profile
  alias for clarity.
- `duckdb_manager.py` (`DuckDBDatabaseManager`, duckdb >= 1.1) — an
  **in-process single-file** backend (no server/credentials; profile takes
  `path` — or `:memory:`, tests-only since it breaks resume — plus optional
  `read_only`). DuckDB's Python API takes `$name`/`?` placeholders and
  autocommits, so a small **DB-API adapter** (placeholder translation
  `%(name)s → $name`, lazy explicit transactions, cursor context manager)
  lets the shared `SQLDatabaseManager` flow and every internal-tables query
  run unmodified; `delete_rows` is overridden (DuckDB reports DELETE counts
  as a result row, not `rowcount`). Upsert is the PostgreSQL `ON CONFLICT`
  shape with the same version guard. The floor is 1.1 because the alert
  step's `timestamp IN %(timestamps)s` list-parameter query only parses from
  duckdb 1.1. Operationally the file is held read-write by **one process at
  a time** (readers need `read_only=True`), so `dtk ui`'s long-lived server
  conflicts with a concurrently spawned `dtk run` — run-then-look; the real
  engine runs in the unit suite (`tests/unit/test_duckdb_manager.py`, no
  Docker). The same manager also speaks **MotherDuck** (DuckDB's serverless
  cloud) through the same `duckdb` client — no new profile type or pip extra
  (rides `[duckdb]`): a `path` of the form `md:<database>` attaches the named
  cloud database (the `motherduck` core extension autoloads on first `md:`
  use — the first connect downloads it, so it needs network access), authed by
  the optional `motherduck_token` profile field passed as the connect config
  (unset → the extension falls back to a `motherduck_token` environment
  variable; an explicit `settings.motherduck_token` wins, the settings-over-pin
  precedent). Everything below the connect is identical (same SQL surface, same
  `ON CONFLICT` upsert, same internal-tables flow), so it is a **full,
  state-capable** backend (`_dtk_*` tables can live on MotherDuck) that also
  doubles as a hybrid-mode source like any full backend. The local-file
  single-writer caveats **do not apply** to `md:` paths — MotherDuck is a
  *served* database, so `dtk ui` and a concurrently spawned `dtk run` against
  the same cloud database coexist (run-then-look is local-files-only). One
  asymmetry: MotherDuck has no `read_only=True` attach, so `read_only` is a
  local-files-only knob, and the strict read-only probe
  (`ensure_locations=False`) skips the forced read-only for `md:` — its purpose
  there (preventing a missing local *file* being created on connect) doesn't
  apply to a served database (the probe still runs no DDL). Tested by
  connect-seam unit tests plus an env-gated real-account smoke
  (`tests/integration/test_motherduck.py`, needs `MOTHERDUCK_TOKEN`).
- `sqlite_manager.py` (`SQLiteDatabaseManager`, stdlib `sqlite3` >= 3.24, no
  extra) — the **local-first WAL state backend** (issue #133): one writer plus
  many readers across processes, so `dtk ui` + a spawned `dtk run` on one file
  work (DuckDB can't). Profile: `path` (or `:memory:`, tests-only),
  `busy_timeout` (seconds, default 30), `read_only` (`file:...?mode=ro`; the
  strict probe `ensure_locations=False` forces it, a missing file fails the
  connect with `sqlite3.OperationalError`, matched by
  `is_duckdb_missing_state_file` like DuckDB). **Location model: one file, the
  `main` database** — no schemas: `get_full_table_name()` is `"main"."<t>"`,
  both locations are `"main"`, and a sqlite profile that sets
  `internal_schema`/`data_schema`/`internal_database`/`data_database` is refused
  at validation. DB-API adapter: `%(name)s -> :name`, tuple/list params expand
  to `(:n__0, ...)` (the alert step's `IN` list), datetimes -> fixed-width
  naive-UTC text `YYYY-MM-DD HH:MM:SS.ffffff` on the way in, and any result string
  of exactly that shape -> `datetime` on the way out (covers `max(timestamp)`
  aggregates that carry no declared type). Lazy transactions: a SELECT runs
  outside any transaction; the first write does `BEGIN IMMEDIATE`; every manager
  operation commits/rolls back before returning, so nothing is left open between
  calls (a parked transaction would block the other process). Upsert is the
  PostgreSQL `ON CONFLICT` shape with the version guard; `table_exists` reads
  `sqlite_master`; `delete_rows` uses the real `rowcount`. Timestamps/booleans
  are `TEXT`/`INTEGER`. `dtk serve` refuses a local SQLite state file like a
  DuckDB one (`--allow-local-state` trial only; `--enable-writes` never).
  Tests: `tests/unit/test_sqlite_manager.py` (incl. a subprocess writer against
  an open reader) and the `dtk init --db-type sqlite` end-to-end in `test_init.py`.

`ProfileConfig.create_manager()` (`detectkit/config/profile.py`) builds the right
backend from `type`; PostgreSQL additionally requires a `database` connect-target,
DuckDB/SQLite a `path` (`port` is optional only for DuckDB/SQLite — a per-type validator
enforces it for the server backends).

### The source-only seam (hybrid mode)

`detectkit/database/source_manager.py` defines `SourceDatabaseManager`, a
minimal ABC — just `execute_query(query, params=None) -> list[dict]` and
`close()` — that captures the **only** contract hybrid mode needs from a source
DB (run a metric's load SQL, return rows). `BaseDatabaseManager` subclasses it,
so every full backend doubles as a source. This lets a **source-only** backend
that can *never* hold `_dtk_*` state (no DDL / upsert / lock methods) still be a
metric's `source_profile`. `ProfileConfig` splits the types into
`STATE_TYPES = {clickhouse, postgres, mysql, mariadb, duckdb, sqlite}` and
`SOURCE_ONLY_TYPES = {snowflake, bigquery, trino}` (allowed `type` = the union): `create_manager()`
**refuses** a source-only type (`"Profile type 'snowflake' is source-only: …"`),
while the new `create_source_manager()` (on both `ProfileConfig` and
`ProfilesConfig`, keyed by profile name) is the pool's construction seam
(`orchestration/task_manager/_base.py`) — it routes a full type through
`create_manager(ensure_locations=False)` (a source runs no DDL, so a read-only
warehouse user connects — v0.93.1; a DuckDB/SQLite source file opens read-only)
and a source-only type to its dedicated source manager.

- `snowflake_manager.py` (`SnowflakeSourceManager`, extra `[snowflake]` →
  `snowflake-connector-python`) — the first source-only backend. Eager connect
  (a bad profile fails fast on pool build); **key-pair** auth (`private_key_path`
  PEM + optional `private_key_passphrase`, first-class and recommended since
  Snowflake retires single-factor service-account passwords through 2026) **or**
  `password`. The session `TIMEZONE` is pinned to **UTC** in the connect
  `session_parameters` (a user `settings` dict merges over it — explicit choice
  wins), because Snowflake's `TIMESTAMP_LTZ` / `CURRENT_TIMESTAMP` otherwise
  coerce via the session default `America/Los_Angeles`; tz-aware UTC results are
  handled by the loader (since v0.62.0). Snowflake uppercases unquoted
  identifiers, so an all-uppercase result column is **folded to lowercase** in the
  returned row dicts (`name.lower() if name.isupper() else name`) — the loader
  reads `row["timestamp"]` / `row["value"]`; deliberately-quoted mixed-case names
  pass through unchanged. Source-only: valid only as a `source_profile`, never as
  state (billing: each query resumes the warehouse with a 60-second minimum, the
  reason hybrid mode keeps state in a cheap local DB).
- `bigquery_manager.py` (`BigQuerySourceManager`, extra `[bigquery]` →
  `google-cloud-bigquery`) — the second source-only backend. Eager connect: a
  `bigquery.Client(...)` alone does no I/O, so construction runs a free
  `SELECT 1` **probe** (no table references, 0 bytes processed on on-demand
  billing) so a bad `project` / credentials / `settings` typo fails fast at
  hybrid-pool build; retries are **bounded** (probe 30s with job-retry off;
  load queries 120s request-retry / 600s job-retry) because the client
  library's defaults treat connection errors as transient and would retry an
  unreachable endpoint for 10+ minutes — a failed probe also closes the
  just-built client so nothing leaks into the pool's cached error. **Auth
  resolution** — `credentials_json_path` (a service-account JSON key file)
  when set, else **Application Default Credentials** (gcloud ADC / an attached
  service account / Workload Identity); a plain-`http://` `api_endpoint`
  *without* a key file — the BigQuery-emulator path — switches to **anonymous**
  credentials so no ADC lookup is attempted (an `https://` override — regional
  `*.rep.googleapis.com`, Private Service Connect — authenticates normally
  via key file/ADC). `dataset`
  becomes the job's `default_dataset` (unqualified table names in the load SQL
  resolve against it); each `settings` key is applied to a per-query
  `QueryJobConfig` and must name a real `QueryJobConfig` property — a typo would
  otherwise be a silently-ignored attribute, so it is **rejected** at the probe
  (`maximum_bytes_billed`, `labels`, …). BigQuery `TIMESTAMP` columns come back
  **tz-aware UTC** (the loader converts to naive UTC since v0.62.0); `DATETIME`
  comes back naive and is taken verbatim (recommend `TIMESTAMP` or a cast for the
  metric's `timestamp` column). **No** column-name folding (unlike Snowflake,
  BigQuery preserves alias case, so `SELECT ts AS timestamp` reaches the loader
  unchanged). Source-only: valid only as a `source_profile`, never as state
  (billing: on-demand queries bill a **10 MiB minimum** of bytes processed per
  referenced table, so frequent small monitoring queries are disproportionately
  expensive — the reason hybrid mode loads from BigQuery and keeps state in a
  cheap local DB; a `settings: {maximum_bytes_billed: …}` guardrail caps a single
  query).
- `trino_manager.py` (`TrinoSourceManager`, extra `[trino]` → `trino`, DB-API) —
  the third source-only backend (lakehouse: Iceberg/Delta/Hive; Athena-like
  dialect). `trino.dbapi.connect` does no I/O, so construction runs a
  `SELECT 1` **probe** (a failure closes the connection). Profile: `host`,
  `port` (validator defaults it to 8080 — `trino` is in `_PORTLESS_TYPES` so the
  generic port-required check skips it), `user` (required explicitly), optional
  `catalog` / `schema` (the shared `schema_name` field) / `settings` (→ session
  properties) / `verify` (bool or CA path) / `http_scheme`. Auth: none,
  `password` (`BasicAuthentication`) or `jwt_token` (`JWTAuthentication`),
  mutually exclusive; credentials need TLS, so `http_scheme` defaults to `https`
  when auth is set and the validator rejects auth + explicit `http`. `timestamp`
  → naive (taken as UTC), `timestamp with time zone` → tz-aware (loader
  converts; both covered by a unit test and the integration test). **No**
  column folding: Trino lowercases bare identifiers but an explicit alias keeps
  its case (verified on a real engine). Query params rejected (the loader
  renders SQL param-less). `tests/integration/test_trino.py` runs a real
  `trinodb/trino` container (built-in `memory` catalog) into a DuckDB state
  file; integration tests are not part of the CI job (which runs
  `-m "not integration"`), run it locally with Docker.

The `TableModel` carries a `version_column` (the last-writer-wins key encoded as
`ReplacingMergeTree(<col>)` on ClickHouse and driving the version-aware upsert on
SQL backends). The `InternalTablesManager` mixins are backend-neutral: they emit
no ClickHouse-only SQL, routing all deletes through `delete_rows` and dedup reads
through `final_modifier` (locked in by `tests/unit/test_internal_tables_agnostic.py`).

`detectkit/core/models.py` holds `TableModel` and `ColumnDefinition` — the
database-agnostic schema spec the manager turns into backend-specific DDL.

`InternalTablesManager` (`detectkit/database/internal_tables/`) is a high-level
façade over a `BaseDatabaseManager`, assembled from per-table mixins
(`_datapoints`, `_detections`, `_tasks`, `_metrics`, `_alert_states`,
`_autotune_runs`, `_schema`, `_maintenance`). It owns all `_dtk_*` knowledge; the
base manager stays generic.
Alongside the resume-cursor readers (`get_last_datapoint_timestamp` /
`get_last_detection_timestamp`) and `load_datapoints`, it exposes
`load_detections(metric_name, detector_id=None, from_timestamp=None,
to_timestamp=None)` — flat per-(detector, timestamp) rows (dedup-correct via
`final_modifier`) that the reporting layer reads back.

### Internal tables (`detectkit/database/tables.py`)

All are auto-created on first run by `ensure_tables()` (idempotent). All are
keyed by `metric_name`, so removing a metric's YAML leaves orphan rows that
`dtk clean` prunes.

- **`_dtk_datapoints`** — gap-filled metric series. Columns: `metric_name`,
  `timestamp`, `value` (Nullable), `seasonality_data` (JSON), `interval_seconds`,
  `seasonality_columns`, `created_at`. PK `(metric_name, timestamp)`,
  engine `ReplacingMergeTree(created_at)`.
- **`_dtk_detections`** — per-detector results. Columns: `metric_name`,
  `detector_id`, `detector_name`, `timestamp`, `is_anomaly`, `confidence_lower/upper`,
  `value` (original), `processed_value` (smoothed/transformed), `detector_params`
  (JSON), `detection_metadata` (JSON: severity/direction/etc.), `created_at`.
  PK `(metric_name, detector_id, timestamp)`, engine `ReplacingMergeTree(created_at)`.
- **`_dtk_tasks`** — pipeline locks + resume state. Columns include `status`,
  `started_at`, `updated_at`, `last_processed_timestamp`, `error_message`,
  `timeout_seconds`. PK `(metric_name, detector_id, process_type)`,
  engine `MergeTree` (replaced via DELETE+INSERT).
- **`_dtk_alert_states`** — alert state per alerting config (not per detector).
  Columns: `metric_name`, `alert_config_id` (hash of the alert config),
  `last_alert_sent`, `last_recovery_sent`, `alert_count`, `updated_at`.
  PK `(metric_name, alert_config_id)`, engine `ReplacingMergeTree(updated_at)`.
- **`_dtk_metrics`** — **informational only** (for dashboards; does not affect
  logic). Mirrors each metric's config (interval, loading params, alert settings,
  tags, enabled). Rewritten every run via DELETE+INSERT. Engine `MergeTree`.
- **`_dtk_incident_state`** — alert-grouping incidents across runs (RFC 0002 phase
  4b; `_incidents.py`). One row per incident (family × channel): `incident_id` (PK),
  `family`, `channel`, `lead_metric`, `status` (open/resolved/expired),
  `opened_at`, `last_activity_at`, `closed_at`, `members_json`, `updated_at`;
  `ReplacingMergeTree(updated_at)`, last-writer-wins upsert elsewhere. **Not** in
  `ensure_tables()`: `ensure_incident_table()` runs only from `dtk run` with
  `correlation.alert_grouping` set; readers treat a missing table as none.
  `purge_metric` drops a metric from its incidents (deleting an emptied one), and
  `list_known_metric_names` skips the `incident:<family>` lock rows in `_dtk_tasks`.
- **`_dtk_autotune_runs`** — one row per `dtk autotune` run (audit trail; does
  **not** affect logic). Inputs + outputs of the whole tuning pipeline: training
  period, `labels_json`, `mode`, `scoring_metric`, `score`,
  `chosen_seasonality_json`, `chosen_detector_type`/`chosen_detector_params_json`,
  `winning_detector_id`, `candidate_detector_ids_json`, `decision_log_json`,
  `generated_config_text`, `status`. PK `(metric_name, run_id)`, engine
  `ReplacingMergeTree(created_at)`. Deliberately excluded from
  `dtk clean --orphaned-metrics` (`_maintenance.METRIC_KEYED_TABLES`).

Dedup strategy: PRIMARY KEY + `INSERT IGNORE` semantics. For datapoints /
detections / alert-states this is reinforced by `ReplacingMergeTree`, which
collapses duplicate keys by the version column (`created_at` / `updated_at`).

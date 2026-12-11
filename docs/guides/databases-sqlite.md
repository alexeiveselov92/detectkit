# SQLite

SQLite is a **local-first state backend** that ships with Python: no server,
no credentials, no pip extra (`sqlite3` is in the standard library). Point a
profile at a file `path` and detectkit keeps its `_dtk_*` state there, in
**WAL mode**.

Its reason to exist next to [DuckDB](databases-duckdb.md): a DuckDB file is
held read-write by **one process at a time**, so a long-lived `dtk ui` and the
`dtk run` it spawns fight over the file (you have to run-then-look). SQLite in
WAL mode allows **one writer plus many readers across processes**, so `dtk ui`
open on a laptop file and a `dtk run` writing to the same file just work.

Good fits:

- **Local-first monitoring** — a laptop or one box, with `dtk ui` always open
  and the pipeline running from cron or from the UI's own run buttons.
- **Hybrid-mode state** — metric SQL runs against a warehouse
  ([Snowflake](databases-snowflake.md), [BigQuery](databases-bigquery.md), …)
  while the small `_dtk_*` state lives in a local file
  (see [Hybrid mode](hybrid-mode.md)).
- **Trying detectkit** — `dtk init demo --db-type sqlite` scaffolds a project
  that runs as is.

## Install

Nothing to install. SQLite 3.24 or newer is required (for `ON CONFLICT`
upserts); every supported Python ships a newer one, and detectkit raises a
clear error at connect if yours is older.

## profiles.yml

```yaml
default_profile: dev

profiles:
  dev:
    type: sqlite
    path: "./detectkit.sqlite"    # file path (created, with its parent directory)
    busy_timeout: 30              # optional, seconds a writer waits for another's lock

  reader:
    type: sqlite
    path: "./detectkit.sqlite"
    read_only: true               # optional; never creates the file, runs no DDL
```

| Field | Required | Notes |
|---|---|---|
| `path` | yes | database file path, or `:memory:` (tests only: state is lost when the process exits, which breaks resume) |
| `busy_timeout` | no | default `30` — seconds a writer waits for another process's write lock before failing |
| `read_only` | no | default `false` — open via `file:<path>?mode=ro` |

There is no port, user or password. A relative `path` resolves against the
project directory for `dtk ui` / `dtk mcp` / `dtk serve`.

## One file, one location

SQLite has no schemas. **Every table lives in one place: the file's `main`
database.** The internal and data locations both report `main`, and detectkit
addresses its tables as `"main"."_dtk_datapoints"` and so on (the `_dtk_`
prefix keeps them clear of your own tables).

So a sqlite profile that sets `internal_schema`, `data_schema`,
`internal_database` or `data_database` is **refused** at load time with a clear
message, rather than silently ignored. Drop those fields.

## Why WAL makes `dtk ui` + `dtk run` work

detectkit opens the file with `journal_mode=WAL`, `synchronous=NORMAL` and a
`busy_timeout`. In WAL mode readers never block the writer and the writer never
blocks readers. detectkit also never leaves a transaction open between
operations (a write opens a transaction and commits before returning; reads
run outside any transaction), so a long-lived `dtk ui` holds nothing that could
block a spawned `dtk run`. Two writers at once do serialize: the second waits
up to `busy_timeout` seconds for the first to commit.

## Types and timestamps

Column types map to SQLite affinities: integers and booleans to `INTEGER`,
floats to `REAL`, strings and JSON to `TEXT`. Timestamps are stored as `TEXT`
in a fixed-width naive-UTC form, `YYYY-MM-DD HH:MM:SS.ffffff`, so they sort and
compare correctly as text; detectkit parses them back to `datetime` on read.

When SQLite is also your metric source (a hybrid `source_profile`, or a state
profile that holds your data), your query may return the `timestamp` column
as text such as `datetime('now')` or a recursive-CTE series; both the
`YYYY-MM-DD HH:MM:SS` text and a real `datetime` work. Use UTC.

## Limits

- **One machine.** WAL needs shared memory between processes, so every process
  must be on the same host. **Network filesystems (NFS, SMB, most container
  bind mounts over a network) are unsupported** for WAL: keep the file on a
  local disk.
- **Not for `dtk serve`.** A local SQLite file is refused as the state of a
  hosted `dtk serve` (and `--enable-writes` never accepts it), the same as a
  local DuckDB file. A hosted server needs a served state database
  ([ClickHouse](databases-clickhouse.md), [PostgreSQL](databases-postgres.md),
  [MySQL/MariaDB](databases-mysql.md) or MotherDuck). `--allow-local-state`
  is a local trial only.
- **Sidecar files.** WAL adds `<file>-wal` and `<file>-shm` beside the
  database while it is open. Back up or move the three together (or let the
  last connection close and checkpoint them away).
- **Write throughput** is that of a single writer: ample for monitoring state,
  not a replacement for a server database under heavy concurrent runs.

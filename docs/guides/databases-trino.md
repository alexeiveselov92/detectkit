# Trino

Trino is a **source-only** backend. A `type: trino` profile works **only** as a
hybrid-mode [`source_profile`](hybrid-mode.md): the database a metric's load SQL
reads from. detectkit's own `_dtk_*` state (datapoints, detections, task locks,
alert state) **cannot** live in Trino, which is a query engine over other
systems' storage, not a transactional store. Pointing `--profile` /
`default_profile` at a Trino profile is refused with a clear error.

## Why Trino: the lakehouse

Trino is the federated SQL engine of the self-hosted lakehouse: Iceberg, Delta
Lake or Hive tables on S3/HDFS/object storage, plus connectors to PostgreSQL,
MySQL, Kafka and more, all queried through one endpoint. If your metrics live
in a lake rather than in a warehouse, detectkit reads them through Trino and
keeps its own bookkeeping in a cheap [DuckDB](databases-duckdb.md) file,
Postgres or ClickHouse (see [hybrid mode](hybrid-mode.md)). Only the actual load
query ever touches the cluster.

The SQL dialect is Trino's (the same lineage as Amazon Athena, so Athena-style
queries translate almost one to one). Because Athena is served by the same
dialect, the Trino backend is also a good way to prototype metrics you intend to
run against Athena.

## Install

```bash
pip install "detectkit[trino]"   # driver: trino (pure-Python DB-API client)
```

## profiles.yml

```yaml
default_profile: state

profiles:
  state:                          # holds every _dtk_* table
    type: duckdb
    path: "./detectkit.duckdb"
    internal_schema: detectkit
    data_schema: main

  lake:                           # source: metric SQL runs here, nothing else
    type: trino
    host: trino.example.com
    port: 8443                    # default 8080
    user: detectkit
    jwt_token: "${TRINO_JWT}"     # or `password:`; omit both for no auth
    catalog: iceberg              # optional session default catalog
    schema: web                   # optional session default schema
    settings:                     # optional Trino session properties
      query_max_run_time: 5m
```

| Field | Required | Notes |
|---|---|---|
| `type` | yes | `trino` |
| `host` | yes | Coordinator host |
| `user` | yes | Trino user (the session identity; set it explicitly) |
| `port` | no | Default `8080` |
| `password` | no | HTTP basic auth; requires `https` |
| `jwt_token` | no | JWT bearer auth; requires `https`; use `${ENV_VAR}` interpolation. Mutually exclusive with `password` |
| `http_scheme` | no | `http` or `https`. Default `https` when `password`/`jwt_token` is set, else `http` |
| `verify` | no | TLS verification: `true` (default), `false`, or a path to a CA bundle |
| `catalog` / `schema` | no | Session defaults so unqualified table names resolve |
| `settings` | no | Session properties sent with every query |

Trino only accepts credentials over TLS, so setting `password` or `jwt_token`
together with `http_scheme: http` is rejected when the profile loads.

## A metric on Trino

```yaml
# metrics/orders_per_min.yml
name: orders_per_min
interval: 1min
source_profile: lake
query: |
  SELECT
    date_trunc('minute', created_at) AS timestamp,
    count(*) AS value
  FROM orders
  WHERE created_at >= timestamp '{{ dtk_start_time }}'
    AND created_at <  timestamp '{{ dtk_end_time }}'
  GROUP BY 1
  ORDER BY 1
detectors:
  - type: mad
    params: { threshold: 3.0 }
```

## Timestamps and column names

- `timestamp` columns come back **naive** and are taken verbatim as UTC;
  `timestamp with time zone` comes back **tz-aware** and the loader converts it
  to naive UTC. Either works for the metric's `timestamp` column. Make sure a
  naive column really holds UTC.
- Trino lowercases unquoted identifiers, and **no column-name folding** is
  applied by detectkit. An explicit alias keeps its case (`AS Value` reaches the
  loader as `Value`), so alias to `timestamp` / `value` (or your configured
  `query_columns`) in lowercase.
- Query parameters are not used: the loader renders the SQL before sending it.

## Connectivity

Connecting runs a `SELECT 1` probe when the hybrid source pool is built, so a
wrong host, port, scheme or credentials fails the run up front (exit 1) rather
than inside the first metric. Nothing is created on the cluster: detectkit only
runs your `SELECT`.

## Testing locally

The integration test (`tests/integration/test_trino.py`) runs the official
`trinodb/trino` image as a single node and uses the built-in `memory` catalog
for fixtures, so you can try the same setup without any lake:

```bash
docker run --rm -p 8080:8080 trinodb/trino
```

```yaml
  lake:
    type: trino
    host: localhost
    user: detectkit
    catalog: memory
    schema: default
```

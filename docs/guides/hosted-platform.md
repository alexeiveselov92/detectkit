# Hosted platform (`dtk serve`)

`dtk serve` runs detectkit as a **shared service**: one process, one address,
any number of projects. It puts the same read tools as [`dtk mcp`](mcp.md) on
an HTTP endpoint, so your team's assistants can reach your monitoring through a
company **MCP gateway** without anyone running detectkit on a laptop.

What ships today is the **read-only MCP endpoint**. A web app and actions
(running the pipeline, proposing config changes, an audit log) come in later
releases. The design is in
[RFC 0001](https://github.com/alexeiveselov92/detectkit/blob/main/docs/rfcs/0001-hosted-control-plane.md).

| | `dtk mcp` | `dtk serve` |
|---|---|---|
| Transport | stdio, launched by one MCP client | Streamable HTTP at `/mcp` |
| Projects | one | several (`list_projects`) |
| Auth | none (local process) | a bearer token from the gateway, plus the person's identity in a header |
| Writes | none | none yet |
| Who runs it | each user | one deployment for the team |

## Install

```bash
pip install 'detectkit[serve]'
```

This installs the [`mcp`](https://pypi.org/project/mcp/) SDK and
[Uvicorn](https://www.uvicorn.org/). Also install the driver for your state
database (`[clickhouse]`, `[postgres]`, `[mysql]`, …). The pipeline and the
rest of the CLI never import the extra.

There is also a container image, built from each release:

```bash
docker pull ghcr.io/alexeiveselov92/detectkit:latest
```

## Quickstart

```bash
export DTK_SERVE_MCP_TOKEN="$(openssl rand -hex 32)"
dtk serve --project /srv/monitoring --host 0.0.0.0 --identity-header X-User-Email
```

It logs one line at start-up and one line per tool call:

```
dtk serve: http://0.0.0.0:8000  /mcp (read-only)  /health  projects=monitoring  auth=bearer  identity_header=X-User-Email
  project monitoring: metrics=42 tables_ready=True backend=clickhouse
  [serve] get_metric_status project=monitoring actor=alice@example.com
```

To try it on your laptop against a local DuckDB project, without a token:

```bash
dtk serve --insecure-no-auth --allow-local-state
```

Both flags exist **for a local trial only**. `--insecure-no-auth` is refused on
any host other than `127.0.0.1`, `localhost` or `::1`.

## Behind an MCP gateway

The intended deployment is **trusted gateway** mode. The gateway signs the
person in and decides which groups may call the server. It then calls
`dtk serve` with its **own** credential plus the person's identity in a header:

```
agent ─► MCP gateway (sign-in, groups, tool selectors) ─► dtk serve /mcp
                       Authorization: Bearer $DTK_SERVE_MCP_TOKEN
                       X-User-Email: alice@example.com
```

- **The bearer** is `DTK_SERVE_MCP_TOKEN`. It is read from the environment only
  and is never a flag, so it doesn't show up in process listings. Requests
  without it get `401`.
- **The identity header** is the one you name with `--identity-header`, for
  example a gateway's claim-to-header email. Today it is logged with every call.
  When actions arrive, roles will be checked against it, and a call without it
  stays read-only.
- **Only the gateway may reach the service.** detectkit trusts the identity
  header, which is safe only if nothing else can send it. Put the service behind
  a network policy that admits the gateway alone.
- **Tool names separate reads from writes.** Every tool starts with a read verb
  (`list_`, `get_`, `query_`, `replay_`) and carries `readOnlyHint: true`.
  Future write tools will never use those prefixes, so a gateway's tool
  selector such as `^(list|get|query|replay)_` keeps a group read-only.

The endpoint is **stateless** with JSON responses, so replicas need no session
affinity. JSON-RPC ids are echoed as sent, string or integer.

## Projects

Pass `--project` once per project, or set `DTK_SERVE_PROJECTS` with the paths
separated by `:` (`;` on Windows). With no project given, `dtk serve` uses the
project the current directory is in. Each project is an ordinary detectkit
project, opened **read-only**: no tables are created, and connecting can't
create a database or schema.

Projects are named by the `name:` in their `detectkit_project.yml`, and two
projects on one server can't share a name. Agents call `list_projects` first,
then pass its `name` as the `project` argument of every other tool. When the
server has exactly one project, `project` may be omitted.

**The state database must be served:** ClickHouse, PostgreSQL, MySQL/MariaDB
or MotherDuck (`md:`). A local DuckDB file is refused. It is single-writer, so
a long-lived server would fight your scheduler's `dtk run` for it.

**Your scheduler keeps running the pipeline.** `dtk serve` reads what
`dtk run` writes. It doesn't schedule anything.

## Tools

`list_projects` plus the ten [`dtk mcp` tools](mcp.md#tools), each with an
optional `project` argument: `list_metrics`, `get_metric`,
`get_metric_status`, `get_project_status`, `query_datapoints`,
`query_detections`, `replay_alerts`, `get_autotune_history`, `get_incidents`,
`get_server_info`.

Every call is **bounded** by `--tool-timeout` (default 60 s). A gateway
usually waits on every backend of a route, so one slow query would otherwise
hold up everyone. A call that runs out of time returns an error that asks you
to narrow the window or limit.

## Health

`GET /health` takes no auth and touches no database. It returns the version
and the project names, for liveness and readiness probes:

```json
{"status": "ok", "version": "0.67.2", "projects": ["monitoring"]}
```

The container image's `HEALTHCHECK` uses it.

## Settings

Everything comes from flags or environment variables. None of it lives in
`detectkit_project.yml`, whose shape doesn't change.

| Flag | Environment | Default | |
|---|---|---|---|
| `--project` | `DTK_SERVE_PROJECTS` | current project | repeatable |
| `--host` | `DTK_SERVE_HOST` | `127.0.0.1` | the image sets `0.0.0.0` |
| `--port` | `DTK_SERVE_PORT` | `8000` | |
| `--profile` | `DTK_SERVE_PROFILE` | each project's `default_profile` | the state profile |
| `--select` | `DTK_SERVE_SELECT` | `*` | the metrics each project exposes |
| `--identity-header` | `DTK_SERVE_IDENTITY_HEADER` | none | |
| `--tool-timeout` | `DTK_SERVE_TOOL_TIMEOUT` | `60` | seconds |
| — | `DTK_SERVE_MCP_TOKEN` | **required** | the gateway's bearer |
| `--insecure-no-auth` | — | off | local trial, loopback only |
| `--allow-local-state` | — | off | local trial with a DuckDB file |

## Container image

`ghcr.io/alexeiveselov92/detectkit:<version>` is built from each release tag.
It includes the `serve` extra and the ClickHouse, PostgreSQL, MySQL/MariaDB
and DuckDB drivers, and runs `dtk serve` on port 8000 as a non-root user.

It carries no project. You can mount yours:

```bash
docker run -p 8000:8000 \
  -e DTK_SERVE_MCP_TOKEN=... -e DTK_SERVE_PROJECTS=/projects/main \
  -e CLICKHOUSE_PASSWORD=... \
  -v "$PWD":/projects/main:ro \
  ghcr.io/alexeiveselov92/detectkit:latest
```

Or build `FROM` it and `COPY` your project in. The same image runs a scheduled
pipeline too (`docker run … ghcr.io/alexeiveselov92/detectkit run --select "*"`),
so the server and the runs share one version. Secrets in `profiles.yml` come
from the environment through `${VAR}` interpolation.

## See also

- [MCP server](mcp.md): the local, stdio version for one assistant.
- [Project UI](project-ui.md): the localhost cockpit.
- [CLI reference: `dtk serve`](../reference/cli.md#dtk-serve)

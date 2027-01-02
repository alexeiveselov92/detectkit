# Hosted platform (`dtk serve`)

`dtk serve` runs detectkit as a **shared service**: one process, one address,
any number of projects. It puts the same read tools as [`dtk mcp`](mcp.md) on
an HTTP endpoint, so your team's assistants can reach your monitoring through a
company **MCP gateway** without anyone running detectkit on a laptop.

It is **read-only by default**. With `--enable-writes`, agents can also start
pipeline runs, unlock and clean. With `--config-writes`, they can also propose
config changes, each as a pull request on your config repository. Every action
is checked against the person's role and written to an audit log. See
[Actions](#actions---enable-writes) and [Config changes](#config-changes---config-writes).
The same reads are also a JSON API at [`/api/v1`](#http-api-apiv1), and a
read-only [web app](#web-app-ui) at `/ui` shows them in a browser. The design is in
[RFC 0001](https://github.com/alexeiveselov92/detectkit/blob/main/docs/rfcs/0001-hosted-control-plane.md).

| | `dtk mcp` | `dtk serve` |
|---|---|---|
| Transport | stdio, launched by one MCP client | Streamable HTTP at `/mcp`, plus a JSON API at `/api/v1` and a web app at `/ui` |
| Projects | one | several (`list_projects`) |
| Auth | none (local process) | a bearer token from the gateway, plus the person's identity in a header |
| Writes | none | opt-in: runs, unlock, clean (`--enable-writes`) |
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
a long-lived server would fight your scheduler's `dtk run` for it. A local SQLite
file is refused too: it is one machine's state, not something a hosted server and
a scheduler should share.

**Your scheduler keeps running the pipeline.** `dtk serve` reads what
`dtk run` writes. It doesn't schedule anything.

## Tools

`list_projects` plus the fifteen [`dtk mcp` tools](mcp.md#tools), each with an
optional `project` argument: `list_metrics`, `get_metric`,
`get_metric_status`, `get_project_status`, `query_datapoints`,
`query_detections`, `replay_alerts`, `get_autotune_history`, `get_incidents`,
`get_related_metrics`, `list_anomaly_events`, `get_anomaly_event`,
`list_alert_groups`, `get_alert_group`, `get_server_info`.

Every call is **bounded** by `--tool-timeout` (default 60 s). A gateway
usually waits on every backend of a route, so one slow query would otherwise
hold up everyone. A call that runs out of time returns an error that asks you
to narrow the window or limit.

## HTTP API (`/api/v1`)

The same reads are also plain JSON over HTTP at `/api/v1`, for scripts and for
the [web app](#web-app-ui). Every route is a `GET`, answers with the same
data as the matching tool (ISO-8601 UTC timestamps, no `NaN`), and sits behind
the same bearer token. The identity header, when sent, is logged per request.
The project is always part of the path:

| Route | Same as |
|---|---|
| `GET /api/v1/projects` | `list_projects` |
| `GET /api/v1/projects/{project}` | `get_server_info` |
| `GET /api/v1/projects/{project}/status?window=&selector=&limit=` | `get_project_status` |
| `GET /api/v1/projects/{project}/metrics?selector=` | `list_metrics` |
| `GET /api/v1/projects/{project}/metrics/{metric}` | `get_metric` |
| `GET /api/v1/projects/{project}/metrics/{metric}/status?window=` | `get_metric_status` |
| `GET /api/v1/projects/{project}/metrics/{metric}/datapoints?from=&to=&limit=` | `query_datapoints` |
| `GET /api/v1/projects/{project}/metrics/{metric}/detections?detector_id=&from=&to=&anomalies_only=&limit=` | `query_detections` |
| `GET /api/v1/projects/{project}/metrics/{metric}/alerts?from=&to=` | `replay_alerts` |
| `GET /api/v1/projects/{project}/metrics/{metric}/autotune-runs?limit=&include_decision_log=` | `get_autotune_history` |
| `GET /api/v1/projects/{project}/metrics/{metric}/incidents` | `get_incidents` |
| `GET /api/v1/projects/{project}/metrics/{metric}/related` | `get_related_metrics` |
| `GET /api/v1/projects/{project}/events?window=&selector=&limit=&multi_metric=&include_unalerted=` | `list_anomaly_events` |
| `GET /api/v1/projects/{project}/events/{event_id}?window=` | `get_anomaly_event` |
| `GET /api/v1/projects/{project}/alert-groups?window=&status=&family=&limit=` | `list_alert_groups` |
| `GET /api/v1/projects/{project}/alert-groups/{group_id}` | `get_alert_group` |
| `GET /api/v1/projects/{project}/relations?derived=` | the project's metric map for the web's Relations place (no MCP tool): `families`, `unattached`, `same_source`, `shared_tables`, `learned`, `learned_links_used`, `alert_grouping`, `looks_derived` (`null` unless `derived=true`, which runs the 30-day lint), `independent` |
| `GET /api/v1/projects/{project}/metrics/{metric}/source` | the metric's YAML text, as written, with its `digest` |
| `GET /api/v1/projects/{project}/metrics/{metric}/report?window=` | the HTML report `dtk run --report` writes, plus a "Part of anomaly events with other metrics" section for the window (see [Project UI](project-ui.md#incidents-what-broke-together)) |
| `GET /api/v1/projects/{project}/metrics/{metric}/report-payload?window=&events=` | the same report as JSON (the metric page's Chart tab); `events=false` leaves out the anomaly-events line |
| `GET /api/v1/projects/{project}/metrics/{metric}/report-events?window=` | that anomaly-events line on its own (`{"events": [...]}`) |
| `GET /api/v1/projects/{project}/activity` | when a run last touched each metric (`{"activity": {metric: ISO}}`), so a page reloads only what moved |
| `GET /api/v1/projects/{project}/metrics/{metric}/history` | archived YAML versions (`metrics/.history/<m>/`), labels files (`incidents/<m>/`), autotune runs and the last run (the History tab) |
| `GET /api/v1/projects/{project}/metrics/{metric}/history-file?file=` | the text of one file from those two folders (anything else is 404) |
| `GET /api/v1/projects/{project}/events/{event_id}/deviation?window=` | the incident page's chart: per member, the gap from its band centre over the incident plus padding, and the alert times |
| `GET /api/v1/projects/{project}/overview?window=&since=` | every metric's `get_metric_status` row from the server's cache, or only those changed after `since` (only with `--overview-refresh`; see [Web app](#a-big-project-opens-at-once---overview-refresh)) |
| `GET /api/v1/projects/{project}/jobs?limit=` | `list_jobs` (only with `--enable-writes`) |
| `GET /api/v1/projects/{project}/jobs/{job_id}?tail=` | `get_job` (only with `--enable-writes`) |

```bash
curl -s -H "Authorization: Bearer $DTK_SERVE_MCP_TOKEN" \
  "https://dtk.internal/api/v1/projects/monitoring/metrics/orders/status?window=7d"
```

- **Read-only.** Any other method gets `405`. Actions stay on the MCP
  [write tools](#actions---enable-writes).
- **Strict query strings.** An unknown parameter, or a number or boolean that
  doesn't parse, is a `400` naming what the route accepts. Booleans are
  `true`/`false` (also `1`/`0`).
- **Errors** are `{"error": "<message>"}`: `400` for a bad request or a project
  with no data yet, `403`, `404` for an unknown project, metric, job or route,
  `504` when the request runs past `--tool-timeout`, `500` for anything
  unexpected (also logged).
- Responses carry `Cache-Control: no-store`.

## Web app (`/ui`)

`/ui` is the [`dtk ui`](../reference/cli.md#dtk-ui) overview served by the
platform, one page per project: `/ui/{project}`. `/ui` alone opens the first
project, and a switcher in the header moves between them. The page shows the same
label-free headline as `dtk ui` (alerting now, alerts a week, noisy, quiet, stale),
the metrics table grouped by folder and filterable by tag, and each metric's
report in the detail view. Every number on it comes from [`/api/v1`](#http-api-apiv1).

- **Links from alerts.** Set the project's [`web_url`](configuration.md#web_url-string-optional)
  to this server's public address, and every alert carries **Open in detectkit**, which
  opens its metric here. Use `web_url: ${DTK_WEB_URL}` and set the variable only on the
  scheduler that runs production, so a run anywhere else sends no link.
- **Incidents, Relations, Activity.** The header's places also show:
  - the incidents, from `/api/v1/…/events` joined with `/api/v1/…/alert-groups`;
  - the project's metric map, from `/api/v1/…/relations`;
  - the jobs and, for operators and up, the audit log (with `--enable-writes`).

  A metric's detail view adds the **Related** strip from `…/metrics/{m}/related`. See
  [the four places](project-ui.md#the-four-places) in `dtk ui`.
- **Read-only by default.** Without `--enable-writes` there is no pipeline panel,
  editor, tune or clean on this page.
- **Actions by role** (with `--enable-writes`). The page learns the viewer's role
  from the identity header and shows the role instead of "read-only". It offers only
  what that role may do, through the [`POST` routes](#the-same-actions-over-http);
  the server checks the role again on every action and audits it (`via: api`).
  - `editor`: the **Run pipeline** panel and the jobs list. A run's `alert` step is
    off: sending alerts needs `operator`.
  - `operator`: the `alert` step, and **Unlock**.
  - `admin`: **Clean stale** on a metric's detail, in two steps (the preview, then the
    confirmation).
  - Anyone who can run may **Stop** their own running job; stopping another
    person's job needs `operator`.
  - With `--config-writes`, an `editor` gets **New metric** and **Edit**: the full
    editor (the Builder form and the YAML tab), with live validation and the Builder's
    channel and profile pickers. Saving is a config change through the store. In `pr`
    mode the buttons read **Propose metric** / **Propose change**, saving opens a pull
    request and nothing changes until it is merged. In `local` mode the file is
    written in place, as in `dtk ui`. **Delete** is offered to `admin` only.
  - `operator` and up see the audit log in **Activity**: the newest actions on this project,
    refused and failed ones included, with who, through which door, and the result.
  - **Tune** on a row opens the metric page's **Tune** tab (`/ui/{project}?metric=…&tab=tune`),
    for every viewer; an old `/tune/{project}/{metric}` link redirects there, and
    `/tune/{project}/{metric}?payload=1` is the cockpit's data as JSON. The knobs recompute in the
    browser over the served state, as in `dtk tune`. **Apply** is there for an `editor`
    on a server with `--config-writes`: it merges the knobs into the metric's YAML as a
    config change (**Propose change** in `pr` mode). **Save incidents** is there for
    anyone identified on such a server and adds a labels file the same way. Everyone
    else gets a preview that writes nothing. **Run autotune** (an `editor`) starts
    the advisory autotune as a job over the window shown, supervised by the incidents
    marked on the page; the cockpit follows the job and re-seeds every knob from the
    winner, and Apply proposes it like any other change. Nothing is persisted until
    then.
- **`?from=&to=`** holds the page's time range (`from=now-7d`, or two UTC minutes such
  as `from=2026-12-08T14:00&to=2026-12-08T18:00`; see
  [Project UI](project-ui.md#the-time-range)); default the last 7 days. Changing it
  updates the address, so a link reopens the same view. An older `?window=` link
  (`24h`, `7d`, `30d`, `90d`, `all`, or any window below) still opens.
- **`window` on the API** takes `all`, any duration back from now (`24h`, `7d`, `6h`,
  `2w`, `90min`) or a UTC range `<from>..<to>` whose end may be `now`
  (`2026-12-04T15:00..2026-12-05T09:00`). The overview cache keeps only
  `24h` / `7d` / `30d` / `90d` / `all` warm; the page reads any other range per metric.
- **Auth.** The page sits behind the same gate as `/mcp` and `/api/v1`, and so do
  the reads it makes. A browser can't add the bearer by itself, so for people use a
  sign-in proxy and its signed assertion: see [Browser sign-in](#browser-sign-in).
  Each page load and each read is logged with the person. For a trial on your own
  machine, `dtk serve --insecure-no-auth --allow-local-state` and open
  `http://127.0.0.1:8000/ui`.

### Browser sign-in

Put a sign-in proxy in front of `dtk serve`: Cloudflare Access, Google Cloud IAP,
Pomerium, or any proxy that adds a **signed JWT** naming the person to every request
it forwards. detectkit has no sign-in code of its own. It verifies that assertion:

```bash
DTK_SERVE_MCP_TOKEN=... dtk serve --project /srv/monitoring --host 0.0.0.0 \
  --identity-header X-User-Email \
  --identity-jwt-header Cf-Access-Jwt-Assertion \
  --identity-jwks-url https://myteam.cloudflareaccess.com/cdn-cgi/access/certs \
  --identity-audience <the application's AUD tag> \
  --enable-writes --config-writes pr ...
```

- A request with a valid assertion needs **no bearer**. The person is the assertion's
  `email` claim (`--identity-claim` to pick another). It replaces anything the request
  sent in `--identity-header`, so nobody can name someone else.
- The assertion must be signed by a key from `--identity-jwks-url` (asymmetric
  algorithms only; the keys are cached and refetched for an unknown key id), carry
  `--identity-audience`, carry `--identity-issuer` when you set it, and not be
  expired (30 s of clock leeway).
- A request with an assertion that does not verify gets `401`, even if it also carries
  the bearer. It never falls back to the bearer path.
- The bearer path is unchanged: the MCP gateway and scripts keep sending
  `DTK_SERVE_MCP_TOKEN` and the identity header.

| Proxy | `--identity-jwt-header` | `--identity-jwks-url` | `--identity-audience` | `--identity-issuer` |
|---|---|---|---|---|
| Cloudflare Access | `Cf-Access-Jwt-Assertion` | `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs` | the application's AUD tag | `https://<team>.cloudflareaccess.com` |
| Google Cloud IAP | `X-Goog-Iap-Jwt-Assertion` | `https://www.gstatic.com/iap/verify/public_key-jwk` | `/projects/<number>/global/backendServices/<id>` | `https://cloud.google.com/iap` |
| Pomerium | `X-Pomerium-Jwt-Assertion` | `https://<route host>/.well-known/pomerium/jwks.json` | the route's host | the authenticate service URL |

Keep `dtk serve` reachable only through the proxy and the MCP gateway. The assertion
proves who signed in at the proxy. The network policy proves that the request came
through it.

### Install as an app

`/ui/<project>` can be installed: in Chrome or Edge, *Install* in the address bar (or
*Add to Home screen* on a phone); on iPhone, Safari's *Share → Add to Home Screen*. It
opens in its own window at the project's overview. There is no offline mode: the app
always shows live state.

Behind a sign-in proxy this works as long as the proxy's session cookie is set for the
site: the page asks for its `manifest.webmanifest` with credentials, so the request
goes through the same session as the page. (Before v0.104.3 the browser fetched it
without the cookie, the proxy redirected it to the login page, and *Install* never
appeared.)

### A big project opens at once (`--overview-refresh`)

By default the page asks for each metric's row separately, so on a project with
hundreds of metrics the table fills in row by row, and every viewer makes the database
compute every row again. With `--overview-refresh SECONDS` (15–30 is a good start), the
server keeps the rows itself:

- The page gets the whole table in one request. Rows the server hasn't built yet show
  as loading and fill in within moments.
- After that the page asks only for what changed since its last read, at the server's
  pace, and patches those rows in place. A hidden tab skips its turn.
- Each pass costs the server one small query (the latest `_dtk_tasks` update per
  metric, which every `dtk run` moves). It rebuilds only the rows of metrics that ran
  since, plus any row older than 5 minutes, because freshness and status depend on
  the clock. A rebuilt row that didn't change isn't sent again.
- The ranges in `--overview-windows` (default `7d`, the page's default) are always kept
  warm. Any other range (another preset, `14d`, a span of dates) is warmed when someone
  opens it and dropped after `--overview-idle` seconds without a viewer (default an
  hour), or for a newer one once `--overview-max-windows` of them are kept (default 8).
  Add the ranges your team opens most, e.g. `--overview-windows 24h,7d,30d`: each costs
  a rebuild of every row at least every 5 minutes, so keep the list short on a big
  project.
- The page doesn't re-read the table when the pipeline writes: following the cache is
  already how it learns what changed.
- After a run, the same pass also computes the pages people open next: each moved
  metric's chart (at the range its page loads for each warm window) and the project's
  incidents. The first viewer after a run gets them ready instead of waiting.
- What those pages take is bounded by `--read-cache-mb` (default 256 MiB per project;
  the least recently used go first). A newer version of a chart replaces the older one
  at once. Give the pod about this plus 300 MiB of memory. Since 0.104.5 that doesn't
  depend on the number of metrics: the incidents read the project in parts.

The cache answers the same rows as `/api/v1/…/metrics/{metric}/status`, read through
`/api/v1/…/overview?window=&since=` (the `cursor` of one answer is the `since` of the
next). Off (the default), that route answers `404` and the page loads row by row as
before.

Without the flag, viewers still share work: every chart, incidents list and row the
server computes is kept until a run touches the metric again (at most 5 minutes for a
range that ends now), so a second viewer, or the same one coming back, gets it at once.
Two viewers asking for the same thing at the same moment cause one computation.

## Actions (`--enable-writes`)

Start the server with `--enable-writes` to register the write tools. Each one
starts the real `dtk` command as a background job, exactly as if it were typed
into a terminal in the project directory. The job takes its own pipeline lock,
the same lock your scheduler's runs take.

| Tool | Does | Role |
|---|---|---|
| `run_pipeline` | `dtk run --select …`. `steps` defaults to `load,detect`, which sends no alert | `editor`; `operator` once `alert` is in `steps` |
| `run_autotune` | an advisory autotune of one metric: the winner, nothing persisted | `editor` |
| `get_job` / `list_jobs` | a job's status, exit code, log tail and result | anyone |
| `stop_job` | stop a running job. Only the server replica that started it can stop it | `editor` for the job's starter; `operator` for anyone else's |
| `preview_unlock` → `unlock` | clear stuck pipeline locks (`dtk unlock`) | `operator` |
| `preview_clean` → `clean` | delete a metric's superseded rows (`dtk clean --execute`) | `admin` |

- **Roles** come from email lists in the environment: `DTK_SERVE_EDITORS`,
  `DTK_SERVE_OPERATORS` and `DTK_SERVE_ADMINS`, separated by commas or spaces
  and matched without regard to case. Each role includes the ones below it.
  Anyone else the gateway identifies is a `reader`. A request **without** an
  identity can read but never act. `--enable-writes` therefore requires
  `--identity-header`.
- **Two steps for destructive actions.** `preview_unlock` and `preview_clean`
  change nothing. They show what would change and return a `confirmation`
  token, which `unlock` / `clean` require. A token is signed. It is valid for
  five minutes, for that exact target and project, and for the person it was
  issued to. Replicas that share `DTK_SERVE_MCP_TOKEN` verify each other's
  tokens.
- **Jobs** are written to the `_dtk_jobs` table when they start, every few
  seconds while they run, and when they end. `get_job` therefore answers from
  any replica, and the history survives a restart. One pipeline job runs per
  project at a time.
- **Audit.** Every write-tool call is appended to `_dtk_audit_log`: who,
  through which door, what, on which target, with which arguments, whether it
  was allowed, denied or failed, and which job it started.
- **Advisory autotune.** `run_autotune` runs the `dtk autotune` search
  (seasonality, detector type, threshold, window, the alert rule) over the
  metric's loaded datapoints, as its own background process. It is advisory,
  like the tune cockpit's Autotune mode: it takes no pipeline lock, never
  blocks a run, and persists nothing — no `_dtk_autotune_runs` row, no
  `__tuned_<id>.yml`, no detections. When the job is `done`, `get_job` returns
  its `result`: the winning detector and parameters, the alert rule, the score
  and the decision log. With `--config-writes` on, it also returns a
  `proposal`, which is the metric's current YAML with the winner merged in.
  `propose_autotune_result` submits that proposal. The search scores against `labels_yaml` if you pass it,
  else against the metric's own labels (the newest `incidents/<metric>/` file),
  else it runs unsupervised. One advisory autotune runs per project at a time.
- **No tool sends an alert itself.** Only a spawned `dtk run` with the `alert`
  step does, the same as when your scheduler runs it.
- **The state database must be served,** even for a trial: a spawned job has
  to write to the same database the server holds open. Neither table is ever
  created unless you pass `--enable-writes`.

Write tools never start with `list_`, `get_`, `query_` or `replay_`. A
gateway that should allow a group to read only can keep the selector
`^(list|get|query|replay)_` on that group's route.

### The same actions over HTTP

With `--enable-writes`, every write tool is also a `POST` under `/api/v1`. Each route
calls the same function as its MCP tool, as the person in the identity header, so
roles, confirmation tokens and the audit row (with `via: api`) are identical.

| Route (`POST /api/v1/projects/{project}/…`) | Body | Tool |
|---|---|---|
| `jobs/run` | `select`, `steps`?, `from`?, `to`? | `run_pipeline` |
| `jobs/autotune` | `metric`, `from`?, `to`?, `labels_yaml`?, `scoring`? | `run_autotune` |
| `jobs/{job_id}/proposal` | — | `propose_autotune_result` |
| `unlock/preview` → `unlock` | `select` (+ `confirmation`) | `preview_unlock` → `unlock` |
| `metrics/{metric}/clean/preview` → `metrics/{metric}/clean` | (`confirmation`) | `preview_clean` → `clean` |
| `proposals` | `yaml`, `folder`? | `propose_metric_create` |
| `metrics/{metric}/proposals` | `yaml`, `base_digest` | `propose_metric_change` |
| `metrics/{metric}/delete/preview` → `metrics/{metric}/delete` | (`confirmation`) | `preview_delete_metric` → `propose_metric_delete` |
| `metrics/{metric}/suppress/preview` → `metrics/{metric}/suppress` | `until` (+ `confirmation`) | `preview_suppress_alerts` → `suppress_alerts` |
| `metrics/{metric}/labels` | `labels_yaml`, `name`? | `save_incident_labels` |
| `jobs/{job_id}/stop` | — | `stop_job` |
| `metrics/{metric}/tune/apply` | the tune cockpit's Apply body (`detectors`, `consecutive_anomalies`, `anomaly_window`, `min_anomaly_share`) | `propose_tuned_config` (no MCP tool; `editor`) |
| `metrics/{metric}/tune/labels` | `yaml`, `name`? | `save_incident_labels` |
| `metrics/{metric}/tune/autotune` | the cockpit's Run autotune body (`yaml`, `window`, `scoring`?) | `run_autotune`; answers with `job_id` and a `poll_url` (`GET …/tune/autotune/{job}`: the status, then the result in the cockpit's shape) |

The metric editor's helpers are `POST`s too, with no MCP tool: `drafts/parse` (`text`:
validate a draft metric YAML and return its parsed mapping), `drafts/osi-inspect`
(`text`) and `drafts/osi-import` (the `dtk osi import` options). They change nothing, so
they need `editor` and write no audit row; a bad draft answers `400` with the reason.

Three reads come with them, also only with `--enable-writes`:
`GET …/metrics/{metric}/config-source` (the YAML as the config store holds it, and the
`digest` a change proposal echoes as `base_digest`), `GET …/proposals?metric=`, and
`GET …/audit?limit=` (the newest audit rows; `operator` and up).

```bash
curl -s -X POST -H "Authorization: Bearer $DTK_SERVE_MCP_TOKEN" \
  -H "X-User-Email: ops@example.com" -H "Content-Type: application/json" \
  -d '{"select": "orders", "steps": ["load", "detect"]}' \
  "https://dtk.internal/api/v1/projects/monitoring/jobs/run"
```

- **The body is a JSON object** and is strict: an unknown or missing field, or a
  value of the wrong type, is a `400` naming what the route accepts. A query string
  on a `POST` is refused.
- **Cross-site requests are refused.** A browser reaches the API through a proxy that
  adds the bearer, so a foreign page must not be able to post through it. A `POST`
  needs `Content-Type: application/json`, which a plain HTML form can't send. A
  request whose `Origin` names another host is a `403`.
- Without `--enable-writes`, any `POST` is a `405`, and the three reads are `404`.

## Config changes (`--config-writes`)

Metric YAML stays the source of truth, and production runs the YAML on your
repository's default branch. So `dtk serve` doesn't edit its own copy.
**Every change becomes a pull request**, opened by a bot account that names
the person who asked. Nothing is live until someone merges it, and your
repository's own CI and review decide.

```bash
export DTK_SERVE_GIT_TOKEN=github_pat_...   # the bot account's token
dtk serve --enable-writes --identity-header X-User-Email \
  --config-writes pr --git-repo acme/monitoring-config --git-path monitoring
```

| Tool | Does | Role |
|---|---|---|
| `get_metric_source` | the metric's YAML on the default branch, plus its `digest` | anyone |
| `list_proposals` | open pull requests detectkit opened (`metric` narrows) | anyone |
| `propose_metric_change` | a new version of one metric's YAML → a pull request | `editor` |
| `propose_metric_create` | a new metric → a pull request adding `metrics/[folder/]<name>.yml` | `editor` |
| `preview_delete_metric` → `propose_metric_delete` | a pull request removing a metric's file, in two steps | `admin` |
| `preview_suppress_alerts` → `suppress_alerts` | silence a metric's alerts until a UTC time, in two steps | `operator` |
| `save_incident_labels` | ground-truth incidents as a new `incidents/<metric>/` labels file | anyone identified |
| `propose_autotune_result` | a finished `run_autotune` job's winner, merged into the metric → a pull request | `editor` |

- **Validated first.** A proposal is checked the same way the `dtk ui` editor
  checks a save: the full metric config and every detector's parameters. An
  invalid config changes nothing.
- **No silent overwrites.** `propose_metric_change` requires the `digest` that
  `get_metric_source` returned as `base_digest`. If the file changed on the
  default branch since it was read, or while the change was being prepared,
  nothing is proposed.
- **What lands on GitHub.** detectkit creates a branch `dtk/<kind>-<metric>-<id>`
  from the default branch's head and commits the file there with a
  `Requested-by: <person> (via mcp)` trailer. It then opens a pull request whose
  body says who asked and that nothing is live until it is merged. It uses only
  the GitHub REST API: no clone, no `git` binary, nothing kept between calls,
  so any replica can serve any request. detectkit never merges.
- **Suppressing alerts** sets `suppress_until` on every alerting block of the
  metric. While the deadline is in the future, the alert step skips the metric;
  loading and detection keep running. The file is edited in place, with comments
  and layout kept, so the PR changes one line per block. The preview shows the
  exact YAML. In `pr` mode the silence **starts only once the PR is merged and
  deployed**, so this is a planned mute, not an instant one. The confirmation
  token is bound to the deadline, so it can't be reused for a longer silence.
- **Incident labels** use the format `dtk tune`'s Label mode writes:
  `incidents:` holds `{start, end}` spans or `{at}` points, each with an
  optional `label`. They are validated, then saved as a **new** versioned file
  (`incidents/<metric>/<metric>[-<name>]-<UTC stamp>.yml`). Labels are never
  overwritten, and `dtk autotune` reads the newest file. Anyone the gateway
  identifies may label.
- **Autotune results** become a change through `propose_autotune_result` with
  the job's `job_id`. The winner replaces the detector the search tuned: the
  same one the tune cockpit opens on, which is the first windowed detector.
  Every other detector is kept verbatim. The alert rule lands on the first
  alerting block, and the change is merged against the file as the default
  branch holds it now. The file is re-emitted, so hand-written comments don't
  survive. The pull request's diff shows every change.
- **Runs use the default branch only.** `run_pipeline` runs the config the
  server was deployed with. It never runs an unmerged proposal.
- **The bot.** Create a dedicated GitHub account, give it write access to the
  config repository only, and put a fine-grained token with *Contents:
  read & write* and *Pull requests: read & write* on that repository in
  `DTK_SERVE_GIT_TOKEN`. That variable is read from the environment only. Like
  every `DTK_SERVE_*` variable, it is never passed to the jobs the server
  starts. At start-up the server checks the token against the repository, so a
  bad token fails right away.
- **Where the project lives in the repository.** Use `--git-path monitoring`
  for a project in the `monitoring/` folder, or `--git-path name=folder` per
  project when the server holds several. The default is the repository root.
  `--git-base` picks another target branch. `--git-api-url` points at GitHub
  Enterprise Server (`https://HOST/api/v3`).

**`local` mode** (`--config-writes local`) is for a single machine whose
working copy is what runs. Changes are written in place, the way `dtk ui`'s
editor saves: the previous version is archived to `metrics/.history/`. There
are no pull requests in this mode, so `list_proposals` is always empty.

## Health

`GET /health` takes no auth and touches no database. It returns the version
and the project names, for liveness and readiness probes:

```json
{"status": "ok", "version": "0.101.1", "projects": ["monitoring"], "writes": false,
 "tables_ready": {"monitoring": true}}
```

The container image's `HEALTHCHECK` uses it. It answers `200` whatever
`tables_ready` says: a project without readable state yet is a working server
that answers "no data yet", not a broken one.

`tables_ready` is the last known answer, never a fresh probe. A project that
started before its state could be read — no `dtk run` yet, the database down,
the database user's grant not yet in place — is probed again on the next
request that needs it (at most every 10 seconds) and, with
`--overview-refresh`, on every warm-up tick, so it starts answering with data
by itself. No restart is needed. Watch `tables_ready` turn `true` here after
fixing access.

When the database answers with an error — a refused login, a setting in the
profile's `settings` that a read-only user may not change, a host that doesn't
answer — the data routes say so: `Can't read the state database: <the
database's message>` instead of "no data yet", and the start-up line under the
project names it too. `/health` never carries that text: it takes no auth.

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
| `--identity-jwt-header` | `DTK_SERVE_IDENTITY_JWT_HEADER` | none | the sign-in proxy's assertion header ([Browser sign-in](#browser-sign-in)) |
| `--identity-jwks-url` | `DTK_SERVE_IDENTITY_JWKS_URL` | none | the proxy's signing keys (https) |
| `--identity-audience` | `DTK_SERVE_IDENTITY_AUDIENCE` | none | the audience the assertion must carry |
| `--identity-issuer` | `DTK_SERVE_IDENTITY_ISSUER` | none | the issuer it must carry (optional) |
| `--identity-claim` | `DTK_SERVE_IDENTITY_CLAIM` | `email` | the claim naming the person |
| `--tool-timeout` | `DTK_SERVE_TOOL_TIMEOUT` | `60` | seconds |
| `--overview-refresh` | `DTK_SERVE_OVERVIEW_REFRESH` | `0` (off) | seconds between cache passes (≥ 1) |
| `--overview-windows` | `DTK_SERVE_OVERVIEW_WINDOWS` | `7d` | ranges kept warm all the time, comma-separated |
| `--overview-idle` | `DTK_SERVE_OVERVIEW_IDLE` | `3600` | seconds an on-demand range stays cached after its last viewer (≥ 60) |
| `--overview-max-windows` | `DTK_SERVE_OVERVIEW_MAX_WINDOWS` | `8` | on-demand ranges cached at once |
| `--read-cache-mb` | `DTK_SERVE_READ_CACHE_MB` | `256` | memory per project for shared answers (charts, incidents, rows); `0` = off |
| — | `DTK_SERVE_MCP_TOKEN` | **required** | the gateway's bearer |
| `--insecure-no-auth` | — | off | local trial, loopback only |
| `--allow-local-state` | — | off | local trial with a DuckDB file |
| `--enable-writes` | `DTK_SERVE_ENABLE_WRITES` | off | the write tools + job/audit tables |
| — | `DTK_SERVE_EDITORS` / `_OPERATORS` / `_ADMINS` | empty | role email lists |
| `--config-writes` | `DTK_SERVE_CONFIG_WRITES` | off | `pr` or `local` (needs `--enable-writes`) |
| `--git-repo` | `DTK_SERVE_GIT_REPO` | — | `OWNER/NAME` (`pr` mode) |
| — | `DTK_SERVE_GIT_TOKEN` | **required in `pr` mode** | the bot account's token |
| `--git-path` | `DTK_SERVE_GIT_PATHS` | repository root | `folder` or `project=folder`, repeatable |
| `--git-base` | `DTK_SERVE_GIT_BASE` | the repository's default branch | |
| `--git-api-url` | `DTK_SERVE_GIT_API_URL` | `https://api.github.com` | GitHub Enterprise Server |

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

# MCP server

`dtk mcp` connects **any AI agent** (Claude Code, Codex, Cursor, VS Code / Copilot,
Gemini CLI, Claude Desktop, any [MCP](https://modelcontextprotocol.io) client) to
detectkit. It gives the agent two things:

- **The detectkit guides, for the installed version.** References (config fields,
  detectors, alerting, every `dtk` command) and step-by-step workflows (set up a
  project, write a metric, tune it, autotune it, report a bug), read on demand with
  `list_guides` / `get_guide` / `search_guides`, plus `validate_metric` to check a
  metric YAML before writing it. They need no project, so the server also starts
  outside one. Because they come from the installed package, they never go stale:
  upgrade detectkit and the agent reads the new text.
- **The project's state**, when it runs inside a project: metric configs, loaded
  datapoints, detector results, replayed alert history, anomaly events, autotune
  runs and labeled incidents. "Which metrics fired this week, and why?" becomes a
  question the agent answers directly.

It is **read-only and isolated**, the same design as `dtk osi`: nothing in the
load → detect → alert pipeline imports it, and it never writes to the database or the
filesystem — see [Read-only guarantees](#read-only-guarantees). To change a metric,
tune a detector or run the pipeline, the agent edits files with its own tools and runs
`dtk tune` / `dtk run` / `dtk ui`, as the workflow guides explain.

This replaces `dtk init-claude` (removed in v0.100.0), which copied the same guides into your repository as
Claude Code files (they went stale after an upgrade and only Claude Code read them).
[Connect your AI agent](../getting-started/ai-agents.md) has the short setup per client
and says which old files are safe to delete.

> **Not the same thing as a database MCP.** A generic database MCP (if you
> already use one) gives an assistant raw SQL access to your warehouse —
> useful, but it doesn't know detectkit's decision logic. `dtk mcp` answers in
> detectkit's own terms: it replays the **real** alert quorum/cooldown/recovery
> logic instead of a raw table scan, and understands metric configs, detector
> identity, and labeled incidents. The two are complementary — nothing stops
> you running both.

## Install

```bash
pip install 'detectkit[mcp]'
```

This installs the [`mcp`](https://pypi.org/project/mcp/) SDK
(`mcp>=1.27,<2`). The core library and the rest of the `dtk` CLI never import
it — only `dtk mcp` needs the extra, and it fails with a clear
`pip install 'detectkit[mcp]'` message if you run it without installing first.

## Quickstart

```bash
cd my_monitoring   # a directory containing detectkit_project.yml
dtk mcp
```

This serves the MCP protocol over **stdio** until EOF/Ctrl-C — it's meant to
be launched by an MCP client, not run standalone in a terminal you watch. One
startup line goes to stderr (project name, resolved root, selector, profile,
metric count, whether the internal tables exist yet); stdout is reserved for
the protocol itself once the server starts.

## Setting it up

[Connect your AI agent](../getting-started/ai-agents.md) walks through this step by
step, with what to ask the agent once it is connected. The command is the same in every client: `dtk mcp`. An MCP client generally launches
it with **no working-directory guarantee**, so point it at your project with
`--project-dir` (or the `DETECTKIT_PROJECT_DIR` environment variable) — see
[Project directory resolution](#project-directory-resolution). Without a project it
serves the guides only, which is what you want for a first-time setup.

The quickest way to get the exact entry for your machine:

```bash
dtk mcp --print-config        # run inside the project; add --select / --profile as needed
```

It prints the `mcpServers` JSON with the absolute path to the `dtk` you're running
(the one inside your virtualenv, if any) and the resolved project directory.

### Clients with an `mcp add` command

```bash
claude mcp add detectkit -- dtk mcp --project-dir /abs/path/to/my_monitoring   # Claude Code
codex mcp add detectkit -- dtk mcp --project-dir /abs/path/to/my_monitoring    # Codex CLI
```

### Clients configured by a file

Most clients read the same `mcpServers` shape — Claude Code's project `.mcp.json`,
Cursor's `.cursor/mcp.json`, Gemini CLI's `.gemini/settings.json`, Claude Desktop's
`claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "detectkit": {
      "command": "dtk",
      "args": ["mcp", "--project-dir", "/abs/path/to/my_monitoring"]
    }
  }
}
```

VS Code (`.vscode/mcp.json`) names the key `servers` and the transport:

```json
{
  "servers": {
    "detectkit": {
      "type": "stdio",
      "command": "dtk",
      "args": ["mcp", "--project-dir", "/abs/path/to/my_monitoring"]
    }
  }
}
```

Narrow what the agent can see by adding `"--select", "tag:critical"` to `args`. If
`dtk` isn't on the `PATH` the client launches with, use the absolute path that
`dtk mcp --print-config` prints. Client config locations change between releases;
check your client's docs if one of these doesn't load.

### Using the guides

Clients differ in what they show. Every client sees the **tools**, so the guides work
everywhere: the server's instructions tell the agent to call `list_guides` before
answering anything detailed. Clients that support more also get:

- **Prompts**: `setup_project`, `new_metric`, `tune_metric`, `autotune_metric`,
  `feedback` — each starts the matching workflow (in Claude Code and VS Code they
  appear as slash commands);
- **Resources**: every guide as `detectkit://guides/<topic>`
  (`detectkit://guides/workflow/new-metric`), to attach to a conversation.

## Project directory resolution

`--project-dir` (or the fallback below) is a **starting point**, not
necessarily the project root itself — each mechanism searches upward from it
for `detectkit_project.yml`, so pointing at a subdirectory still resolves. In
order:

1. **`--project-dir <path>`** — searched upward for `detectkit_project.yml`.
2. **`$DETECTKIT_PROJECT_DIR`** environment variable — same upward search.
3. **The current working directory** — searched upward. Only useful when
   `dtk mcp` is launched with a known `cwd` (e.g. you start it by hand from
   inside the project to test it); most MCP clients don't guarantee one, so
   don't rely on this in a client config.

If none resolves, the server still starts and serves the guides only: every data
tool answers an error naming the three mechanisms it tried and how to create a
project (`dtk init <name>`). The same happens when the project's state database
can't be reached, so an agent can still help you fix `profiles.yml`.

## Tools

Every tool call is read-only and answers within the server's session scope
(see [Session scope](#session-scope-select) below).

### The guides (no project needed)

| Tool | Parameters | Returns |
|---|---|---|
| `list_guides` | — | Every guide with its kind (`guide` or `workflow`), a one-line summary, its size and section headings. References: `overview`, `cli`, `project`, `metrics`, `detectors`, `alerting`, `autotune`. Workflows: `workflow/setup-project`, `workflow/new-metric`, `workflow/tune`, `workflow/autotune`, `workflow/feedback`. |
| `get_guide` | `topic`, `section=None` | One guide as markdown. `section` returns one heading's part (case and punctuation ignored, a unique prefix is enough); a workflow may drop the `workflow/` prefix. |
| `search_guides` | `query`, `limit=8` | The sections where every word of `query` appears, best first, with a snippet; read one with `get_guide(topic, section)`. `limit` at most 30. |
| `validate_metric` | `yaml_text` | Checks a metric YAML the way `dtk ui`'s editor does (the full config plus building every detector): `valid` with the name, interval, detector types and alerting blocks, or `valid: false` with the reason. Writes nothing; channel and profile names are not checked against `profiles.yml`. |

### The project's state

| Tool | Parameters | Returns |
|---|---|---|
| `list_metrics` | `selector="*"` | Every matching metric's name, `metrics/` location, tags, enabled flag, interval, configured detector types, a one-line alert-rule summary, and its declared `lineage` (or `null`). |
| `get_metric` | `name` | One metric's full config: description, tags, interval, loading params (start time, batch size, resolved `loading_delay`, resolved hybrid-mode `source_profile` *name*), seasonality columns, every detector's type + params, every alerting block (channels by *name* only), `ai_context`, `lineage`, `false_alert_budget`, and the metric's SQL text (inline or read from `query_file`). |
| `get_metric_status` | `name`, `window="7d"` | One metric's live health: the same row `dtk ui`'s overview table shows — freshness, point/anomaly counts, alert frequency (per day and per week), whether an alert is **open**, the share of the window **in alert**, the **longest quiet** stretch, a label-free **`health`** status (`alerting` / `noisy` / `stale` / `ok` / `quiet` / `no_data` / `disabled` / `error`, with a reason), the stale-detector-generation count, and (when labels exist) recall/false-alert-rate quality — computed by **replaying** alerts, not by reading last-writer-wins state. `window` is `24h`/`7d`/`30d`/`90d`/`all`, any duration (`6h`, `2w`, `90min`), or a UTC range `<from>..<to>` whose end may be `now` (`2026-12-04T15:00..2026-12-05T09:00`); every tool with a `window` takes the same forms, and a range in the past is respected at both ends. |
| `get_project_status` | `window="7d"`, `selector="*"`, `limit=50` | `get_metric_status` for every metric matching `selector`, capped at `limit` (hard cap 200) even though `total_metrics` reports the full matched count, plus a `health` summary that counts the returned metrics per status ("which monitors are failing now"). |
| `query_datapoints` | `metric`, `from_ts=None`, `to_ts=None`, `limit=1000` | Raw loaded `{timestamp, value}` rows, newest first (`value` is `null` for a gap-filled missing point). `limit` hard cap 5000; page by moving `to_ts` backward for a longer span. |
| `query_detections` | `metric`, `detector_id=None`, `from_ts=None`, `to_ts=None`, `anomalies_only=False`, `limit=1000` | Per-detector results: value, confidence band, anomaly flag; newest first. Omitting `detector_id` returns every stored generation, including ones superseded by a retune. `limit` hard cap 5000. |
| `replay_alerts` | `metric`, `from_ts=None`, `to_ts=None` | Reconstructs the anomaly/recovery/no-data timeline a period actually fired, using the same pure replay engine `dtk run --report` and `dtk ui` use (re-walks quorum/consecutive/fraction-rule/cooldown/recovery over stored detections) — **not** `_dtk_alert_states` (last-writer-wins state, not an event log). No dispatch happens; nothing is sent. |
| `get_autotune_history` | `metric`, `limit=5`, `include_decision_log=False` | Past `dtk autotune` runs, newest first: run id/timestamp/status/mode/scoring metric/score, chosen detector type + params + seasonality, winning `detector_id`. `limit` hard cap 50; the full per-stage decision log is opt-in (large). |
| `get_incidents` | `metric` | The ground-truth incidents labeled via `dtk tune` (Label/Review mode + Save incidents) — the newest versioned file under `incidents/<metric>/`. An empty list is normal (never labeled), not an error. |
| `get_related_metrics` | `name` | How other metrics relate to this one **by structure**. `structural`: through declared [`lineage`](configuration-metrics.md#lineage-object-optional) — the family's `total`, a coarser `parent`, finer `slice`s, `sibling` slices, `ratio`s built on the measure, or a ratio's `part`s. These move together by construction: one event, never independent corroboration. `same_source`: metrics whose SQL reads the same table (`sources` lists this metric's; `shared_tables` are tables most of the project reads, like a calendar grid, which don't count). Reading tables needs `sqlglot` (`detectkit[osi]`); `sources_error` says why they're unknown. If the project sets [`correlation.scope_tags`](configuration.md#correlation-object-optional), `same_source` only looks within the metric's scope(s) (`scope_metrics` is their size) and the shared-table rule is judged per scope; declared lineage still crosses scopes. `learned`: co-anomaly links from [`dtk correlate`](../reference/cli.md#dtk-correlate), each `{metric, direction, share, lift, p_value, episodes, co_episodes, lag_seconds, learned_at, window_start, window_end}`; `out` means the other metric breaks when this one does, `in` the reverse; `[]` when `dtk correlate` never ran. `looks_derived`: pairs with no declared lineage whose stored numbers look structural (the [`dtk lineage check`](../reference/cli.md#dtk-lineage-check) lint over the last 30 days, skipping pairs under [`correlation.independent`](configuration.md#correlation-object-optional)), each `{metric, role, reasons, points, contained, share, share_spread, residual_corr}`; `role` is `part` (the other looks like a slice of this metric), `whole` (the reverse) or `moves_together`; `[]` without stored state. A hint to declare lineage, never a grouping. |
| `list_anomaly_events` | `window="7d"`, `selector="*"`, `limit=50`, `multi_metric=False`, `include_unalerted=False` | **What broke, grouped into events across metrics**, newest first. An event groups anomaly and no-data episodes that overlap in time **and** are related by structure: one [`lineage`](configuration-metrics.md#lineage-object-optional) family (a total and its slices, a ratio and its parts) or a common source table. The `headline` is the family's total when it's in the event, else the biggest deviation. Time overlap alone never merges: metrics that were anomalous at the same time without a structural link are listed in `also_anomalous`. With `correlation.scope_tags`, same-source edges and `also_anomalous` neighbours are limited to metrics sharing a scope with a member. By default only events where some member alerted are listed (`include_unalerted` adds the blips; `unalerted_hidden` counts the ones left out). Each member carries its `direction` and `deviation` (median off the band center). With [`correlation.learned_links`](configuration.md#correlation-object-optional) on, learned links also join members as `co_anomaly` edges (evidence: `from`, `to`, `share`, `lift`, `lag_seconds`). Computed from stored detections, like `replay_alerts`. `limit` hard cap 500. |
| `get_anomaly_event` | `event_id`, `window="7d"` | One event in full: each member's episode (start, end, points, direction, `deviation` from the band center, `alerted`, `open`), a slice's `share_of_headline_deviation` (which slice the event lives in), the `edges` that joined them (`lineage` / `same_source`), and the `also_anomalous` neighbours with their own event ids. Use the same `window` as the listing: an id hashes the event's start and members. |
| `list_alert_groups` | `window="7d"`, `status=None`, `family=None`, `limit=50` | With [alert grouping](alerting.md#incidents-across-runs) on: what reached a channel as **one incident** across runs. Each group has `group_id`, `family`, `channel`, `lead_metric`, `status` (`open` / `resolved` / `expired`), `opened_at` / `last_activity_at` / `closed_at`, `duration_seconds`, `still_anomalous` and `members` (`first_alert`, `last_alert`, `recovered_at`). Newest opened first, active within `window`; `limit` hard cap 500. Empty when the project doesn't group alerts. Not the `dtk tune` labels (`get_incidents`). An anomaly event delivered as a group carries its ids in `alert_groups`. |
| `get_alert_group` | `group_id` | One alert group in full (same shape). The id comes from `list_alert_groups`, an event's `alert_groups`, or `dtk run --json` (`alert_groups[].incident_id`). |
| `get_server_info` | — | This server's identity: detectkit version, project name/root, profile/backend type, the session's `selector`, metric count, `tables_ready`, `project_open`, and `read_only: true`. A good first call to confirm which project/scope you're talking to. Without a project it answers `project_open: false` and the reason. |

Every timestamp crossing the tool boundary is an ISO-8601 UTC string
(`2026-07-01T00:00:00Z`); every number is a plain JSON `float`/`int`/`null`
(never a numpy type, never `NaN`).

## Read-only guarantees

`dtk mcp` contains **zero write paths** — by design, not by convention:

- **No DDL.** It never calls `ensure_tables()`. If the internal `_dtk_*`
  tables don't exist yet (no `dtk run` has ever completed for this project),
  every data tool answers with a clear "no data yet — run `dtk run` first"
  error instead of creating them or leaking a raw driver error. The server
  checks again on the next call (at most every 10 seconds), so once the first
  `dtk run` lands it answers with data — no restart needed.
- **No pipeline execution.** It never runs load/detect/alert, and it holds
  the `dtk run` pipeline lock at no point — a live `dtk run` and a live
  `dtk mcp` session can coexist without contention (the server serializes its
  own tool calls over one DB connection; see [Caveats](#caveats)).
- **No config/label writes.** Explicitly excluded: applying a tuned config
  (`dtk tune`'s Apply), the `dtk ui` metric-file create/edit/delete routes,
  job/subprocess spawning, writing incident labels (`dtk tune`'s Save
  incidents), and any `save_*`/`delete_*` internal-table call. Nothing here
  can edit a metric YAML, spawn a subprocess, or mutate a database row.
- **Channel secrets are never exposed.** `get_metric`'s alerting blocks list
  channels by **name** only (`channels: ["mattermost_ops"]`) — webhook URLs,
  passwords, tokens and other connection details live in `profiles.yml`,
  which this server never reads. The resolved hybrid-mode `source_profile` is
  likewise surfaced as a profile *name*, never its connection.

### Session scope (`--select`)

The server's startup `--select` selector (default `*`, everything) is an
access-control boundary, not just a default filter: every tool that names a
metric refuses one outside that set, and `list_metrics` /
`get_project_status` intersect their own `selector` argument with it — a
tool-call selector can **narrow** the session's scope but never **escape**
it. Whoever launches the server decides which metrics an assistant may read
by choosing `--select` at startup; a second, more permissive `--select`
argument at call time can't widen that later.

## Caveats

- **One DB connection, serialized.** Like `dtk ui`, `dtk mcp` holds a single
  database connection for its whole session; every tool call takes an
  in-process lock around it, so concurrent tool calls from one client queue up
  rather than racing. This is fine for interactive assistant use — it isn't
  built for high-throughput automated querying.
- **"No data yet" means run the pipeline first, not that the server is
  broken.** A fresh project (or one you haven't run `dtk run` on yet) answers
  every data tool with the friendly error described above. `get_server_info`
  reports `tables_ready: false` so an assistant can check this proactively
  before calling anything else; it turns `true` by itself once the tables
  exist and the server can read them. When the database itself refuses (a
  wrong password, a setting a read-only user may not change), the error says
  `Can't read the state database: …` with the database's own message instead.
- **No ephemeral/in-memory state to worry about.** Unlike a demo MCP server
  backed by `:memory:` storage, `dtk mcp` reads your project's real,
  persistent `_dtk_*` tables through the same profile `dtk run` uses —
  restarting the MCP server loses nothing, because it holds no state of its
  own. (The one exception is a `:memory:`-mode DuckDB *profile*, if you've
  configured one — that's a property of your `profiles.yml`, not of `dtk mcp`.)
- **A session's scope is fixed at startup.** Adding a metric to the project
  after `dtk mcp` starts won't appear in that session (`list_metrics`
  re-evaluates `selector` against the metric set snapshotted at startup, not
  a live filesystem watch) — restart the server to pick it up.

## See also

- [Hosted platform (`dtk serve`)](hosted-platform.md) — the same tools over
  HTTP for a team, behind a company MCP gateway.
- [CLI reference](../reference/cli.md#dtk-mcp) — `dtk mcp` flags.
- [GitHub Action](github-action.md) — the other automation surface: run the
  pipeline itself in CI, rather than reading its results.
- [Project UI](project-ui.md) — the same replayed-alert data as a browser
  cockpit, for a human instead of an assistant.
- [Tuning by hand](tuning.md) — where labeled incidents (`get_incidents`) come
  from, and where a config an assistant investigated gets changed.

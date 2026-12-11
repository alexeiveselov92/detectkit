# Configuration

This guide explains all configuration options in detectkit.

> **This reference is split into focused pages:**
>
> - **This page** — config-file overview and `detectkit_project.yml` (project settings).
> - [Profiles](configuration-profiles.md) — database connections and alert channels (`profiles.yml`).
> - [Metrics](configuration-metrics.md) — metric definitions (`metrics/*.yml`): query, interval, detectors, alerting, examples.

## Configuration Files

detectkit uses three main configuration files:

1. **`detectkit_project.yml`** - Project-level settings
2. **`profiles.yml`** - Database connections and alert channels
3. **`metrics/*.yml`** - Individual metric definitions

## Project Configuration

File: `detectkit_project.yml`

### Basic Structure

```yaml
# Project name — also labels every alert ("[my_monitoring] Alert: …") so
# multiple projects sharing one channel stay distinguishable while keeping the
# default brand bot name + avatar. See the Alerting → Channels guide.
name: my_monitoring

# Project version (optional)
version: "1.0"

# Paths
paths:
  metrics: metrics            # Directory with metric YAML files
  sql: sql                    # Directory with SQL query files
  templates: templates        # Directory with custom alert templates

# Default profile
default_profile: prod

# Default table names (can be overridden per metric)
tables:
  datapoints: _dtk_datapoints
  detections: _dtk_detections
  tasks: _dtk_tasks
  metrics: _dtk_metrics

# Default timeouts (seconds)
timeouts:
  load: 3600                  # Data loading timeout
  detect: 7200                # Detection timeout
  alert: 300                  # Alerting timeout
```

> **Note**: `dtk run` currently resolves metric files from the literal
> `<project>/metrics` directory regardless of the `paths.metrics` override —
> the override is not yet honoured for metric discovery.

### Available Options

#### `name` (string, required)
Project identifier used in logs and task management.

#### `version` (string, optional)
Project version label (default: `"1.0"`). Purely informational.

#### `paths` (object, optional)
Directory paths relative to project root.

- **`metrics`** (default: `"metrics"`) - Where metric YAML files are located
- **`sql`** (default: `"sql"`) - Where SQL query files are located
- **`templates`** (default: `"templates"`) - Where custom alert templates are located

#### `default_profile` (string, required)
Name of the default database profile to use (from `profiles.yml`).

#### `tables` (object, optional)
Default names for internal tables:

- **`datapoints`** (default: `"_dtk_datapoints"`) - Stores loaded metric data
- **`detections`** (default: `"_dtk_detections"`) - Stores detection results
- **`tasks`** (default: `"_dtk_tasks"`) - Stores task execution state
- **`metrics`** (default: `"_dtk_metrics"`) - Stores metric configuration state

#### `timeouts` (object, optional)
Operation timeouts in seconds:

- **`load`** (default: `3600`) - Data loading timeout
- **`detect`** (default: `7200`) - Detection timeout
- **`alert`** (default: `300`) - Alerting timeout

#### `lineage` (string, optional)

`optional` (default) or `required`. With `required`, every metric must declare a
[`lineage`](configuration-metrics.md#lineage-object-optional) block, or the project
fails to load. Use it when metrics are generated: the generator knows the measure and
the slice it built each query from, so the guarantee costs it nothing, and a metric
that slips through without its structure is refused instead of being mistaken for an
independent signal.

```yaml
# detectkit_project.yml
lineage: required
```

#### `correlation` (object, optional)

Splits a large project into **correlation scopes** for the cross-metric reads
(`get_related_metrics` and anomaly events).

```yaml
# detectkit_project.yml
correlation:
  scope_tags: [product_a, product_b]
```

A metric belongs to the scope of each listed tag it carries (its metric-level `tags`);
a metric carrying none of them belongs to one shared "rest" scope. Same-source
relations are only found between metrics that share a scope, and the "shared
dimension" rule (a table read by more than half the scope and at least 3 metrics never
relates metrics) is judged per scope, so a calendar grid that every metric of one
product joins counts as a shared dimension within that product. An event's
`also_anomalous` neighbours are limited the same way. Declared
[`lineage`](configuration-metrics.md#lineage-object-optional) crosses scopes, since it
is a statement, not an inference. Unset or empty, the whole project is one scope.
Entries must be non-empty strings; duplicates are dropped. It is read-only metadata:
load, detect, alert, ids and alert decisions never read it.

```yaml
correlation:
  learned_links: true     # default false
  independent:            # pairs confirmed unrelated
    - [sessions, signups]
```

`learned_links` lets the co-anomaly links that [`dtk correlate`](../reference/cli.md#dtk-correlate)
learned join anomaly events as `co_anomaly` edges (the evidence carries the share, lift
and lag). Declared lineage and same-source edges still win where they hold. Off, the
links are only shown by `get_related_metrics`, never used to group. They are advisory:
they cover cross-measure relations nothing declares, and are never learned inside a
lineage family.

```yaml
correlation:
  alert_grouping:
    window: 30min   # default; how long a resolved incident stays joinable
    max_open: 24h   # default; an incident with no member activity this long closes
```

`alert_grouping` (opt-in; unset = off) folds the alerts of one lineage family that
fire in the same `dtk run` into one message per channel. `window` and `max_open` take a
duration string or seconds and are validated at load (an invalid value is refused).
They drive incident state across runs: a member firing in a later run joins the
family's open incident (or one resolved less than `window` ago) with a short
follow-up, and an incident idle for `max_open` closes silently. A metric opts out with
[`alert_grouping: false`](configuration-metrics.md#alert_grouping-boolean-default-true).
See [Grouping alerts by lineage](alerting.md#grouping-alerts-by-lineage-optional).

`independent` lists metric pairs you have checked and found unrelated, so
[`dtk lineage check`](../reference/cli.md#dtk-lineage-check) and the `looks_derived` field of
`get_related_metrics` stop flagging them as looking derived. Each entry is two
different metric names (order doesn't matter; duplicates are dropped). An entry naming a
metric the project doesn't define is reported as a stale confirmation (a warning, not a
failure). Metadata only.

#### `error_alerting` (object, optional)

Project-scoped error alerting. Catches any exception
from `TaskManager.run_metric` (DB outage, query timeout, lock acquisition
failure, channel HTTP error, etc.) and ships **one** alert through the
named channels. After the alert fires the rest of the `dtk run`
invocation aborts — if the source DB is down there's no point loading
the next 30 metrics.

```yaml
# detectkit_project.yml
error_alerting:
  enabled: true                       # default: false
  channels:                           # channel names from profiles.yml
    - mattermost_oncall
    - email_oncall
  mentions: [oncall_engineer, here]   # optional, same syntax as metric mentions
  timezone: "Europe/Moscow"           # optional, used for {timestamp} display
  template: |                         # optional, see template variables below
    detectkit pipeline failed
    Metric: {metric_name}
    {error_type}: {error_message}
    Time: {timestamp} ({timezone})
    {mentions}
```

**Fields**:

- **`enabled`** (default: `false`) - Master switch.
- **`channels`** (default: `[]`) - Channel names from `profiles.yml`. If
  none resolve, error alerting silently no-ops.
- **`template`** (default: `null`) - Custom message body. Default is
  `"Pipeline failed for metric: {metric_name}\n...Time: {timestamp}\nError: {error_type}: {error_message}\n{mentions_line}"`.
- **`mentions`** (default: `[]`) - Same syntax as metric-level mentions.
- **`timezone`** (default: `null` / UTC) - Display timezone for `{timestamp}`.

**Template variables** (in addition to `{metric_name}`, `{timestamp}`,
`{timezone}`, `{mentions}`, `{mentions_line}`, `{description}`,
`{description_line}`):

- `{error_type}` - Exception class name (e.g., `ConnectionRefusedError`)
- `{error_message}` - Exception `str(exc)`
- `{status}` - Always `"ERROR"`
- `{project_name}` - Project `name` from `detectkit_project.yml`.
  Empty string when not set.
- `{project_name_prefix}` - `"[<project_name>] "` when set, empty
  otherwise. **Every** default alert title/headline/subject
  (anomaly, recovery, no-data and error) leads with this prefix so
  multi-project channels stay distinguishable
  (`[my_monitoring] Pipeline error: <startup>`).

**Behaviour notes**:

- **One alert per `dtk run`.** Subsequent metric failures in the same
  invocation are suppressed via an in-memory flag.
- **Run aborts** after the first error alert (`result["abort_run"] = True`
  → CLI breaks the metric loop).
- **No persistent cooldown** between separate `dtk run` invocations.
  Storing state in the DB doesn't help when the DB itself is down, and
  a local file would break the dbt-style stateless model. Use cron
  schedule cadence to space out repeated alerts — and note that `dtk run`
  itself exits `1` on this failure (see [Exit
  Codes](../reference/cli.md#exit-codes)), so a scheduler can gate on that
  directly rather than relying on `error_alerting` reaching a channel.
- A flaky channel cannot crash the run — dispatch is wrapped in its
  own `try/except`.

#### `web_url` (string, optional)

The address of this project's web app: where [`dtk serve`](hosted-platform.md) shows
`/ui`, the part before `/ui`. When it is set, every anomaly, recovery and no-data
alert on every channel gets one more link, **Open in detectkit**, that opens the
metric in the web app (`<web_url>/ui/<project>?metric=<name>`): its chart, its
alerts and its related metrics.

When it is unset, alerts carry no such link and render exactly as before. Leave it
unset wherever the web app isn't deployed, so nobody gets a link that leads
nowhere.

`${VAR}` reads the environment. That lets one config work in both places: set
`DTK_WEB_URL` only where the web app runs (the production scheduler), and a run
anywhere else, with the variable unset or empty, sends no link.

```yaml
# detectkit_project.yml
web_url: ${DTK_WEB_URL}            # e.g. https://detectkit.example.com
```

The link joins the alert's other [`links`](configuration-metrics.md) in the compact
`Links` line. If an alerting block already has a link named `Open in detectkit`, that
one wins. `dtk test-alert` shows the link too.

#### `alert_help_url` (string | bool, optional)

Every default-rendered alert (anomaly, recovery, no-data, error) on every
channel carries a **"How to read this alert"** link that points
non-operator stakeholders to a plain-language interpretation guide. This
option controls where that link goes. It is tri-state:

- **unset / `null`** (default) — links to the official detectkit guide,
  [`/guides/reading-alerts/`](reading-alerts.md)
  (`https://dtk.pipelab.dev/guides/reading-alerts/`).
- **a URL string** — links to your own runbook/wiki page instead.
- **`false`** — hides the link entirely.

```yaml
# detectkit_project.yml

# Point stakeholders at your own runbook instead of the official guide:
alert_help_url: https://wiki.example.com/runbooks/reading-detectkit-alerts

# …or hide the "How to read this alert" link on every channel:
# alert_help_url: false
```

**Per-channel rendering**:

- **Slack / Mattermost / generic webhook** — a clickable
  "How to read this alert" label in the compact `Links` line (alongside
  the `Dashboard` label and any extra `links`), never a raw URL — using
  each platform's link syntax (Slack `<url|label>`, Mattermost/generic
  markdown links).
- **Telegram** — appended to the links line (after the optional "Open
  dashboard" link) as a "How to read this alert" link.
- **Email** — in the footer, after "Sent by detectkit · &lt;project&gt;"
  (and any CC), a clay-colored "How to read this alert →" link.
- **Discord** — a clickable label in the same compact Links line as the
  webhook family.
- **Microsoft Teams / Google Chat** — an `Action.OpenUrl` button / card
  button, alongside the dashboard and extra links.
- **ntfy** — one of the up to 3 `view` action buttons on the notification.
- **Templates** (custom + plain-text defaults) — exposed as `{help_url}`
  (raw URL, empty when unset) and `{help_line}`
  (`"How to read this alert: <url>\n"`, empty when unset), mirroring the
  existing `{dashboard_url}` / `{dashboard_line}`.

#### `false_alert_budget` (float, optional)

A project-wide **target false-alert rate** (FDR) for manual tuning — a fraction in
`(0, 1]`, e.g. `0.3` for "at most 30% of fired alerts should be false". The
[`dtk tune`](tuning.md) cockpit flags, gently, when a metric's false-alert rate
exceeds this budget. A per-metric `false_alert_budget` overrides it; unset, a lax
built-in default of `0.5` is used.

```yaml
# detectkit_project.yml
false_alert_budget: 0.3
```

This is purely a tuning aid — it only annotates a number you can already see in the
cockpit; it never affects the load/detect/alert pipeline.

#### `loading_delay` (string or int, optional)

A project-wide default **data-maturity delay** — how long after an interval
closes an upstream source needs before its data is complete (e.g. one dbt
project that every metric reads from and that finishes a few minutes after
each run). A per-metric [`loading_delay`](configuration-metrics.md#loading_delay-string-or-int-optional)
overrides it; setting it to `0` on a metric opts that metric out of the
project default.

```yaml
# detectkit_project.yml
loading_delay: "5min"
```

Only set this project-wide when your metrics genuinely share one upstream
schedule — otherwise configure it per metric. See the
[Configuring Metrics guide](configuration-metrics.md#loading_delay-string-or-int-optional)
for the full behavior and the detection-latency trade-off it introduces.

#### `source_profile` (string, optional)

**Hybrid mode**: a project-wide default `profiles.yml` profile whose database
runs metric SQL, while all `_dtk_*` state (datapoints, detections, task
locks, alert state) stays in the active **state** profile — the one `dtk run`
is already connected to for everything else. A per-metric
[`source_profile`](configuration-metrics.md#source_profile-string-optional)
overrides it; unset on both means every metric's SQL runs through the state
profile itself (today's behavior, unchanged).

```yaml
# detectkit_project.yml
source_profile: warehouse
```

Useful when most metrics read from the same source database that differs
from where you want `_dtk_*` state to live — typically a warehouse that bills
per query/compute, paired with a cheap local state database. See the
[Hybrid Mode guide](hybrid-mode.md) for the full config example, what runs
where, and the operational caveats.

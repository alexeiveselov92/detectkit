# Alerting Guide

This guide explains how to configure and customize alerting in detectkit.

> **This guide is split into focused pages:**
>
> - **This page** — how alerting works + the quorum / direction / consecutive filtering rules.
> - [Alert channels](alerting-channels.md) — Mattermost, Slack, Telegram, Email,
>   Discord, Microsoft Teams, Google Chat, ntfy, generic webhook (incl. a
>   Rocket.Chat recipe).
> - [Multiple alert blocks](alerting-multiple-blocks.md) — route one metric to several independent alert rules.
> - [Reading an alert (for stakeholders)](reading-alerts.md) — what a received alert means and what to do.
> - [Cooldown, suppression & recovery](alerting-cooldown-recovery.md)
> - [No-data & error alerts](alerting-no-data-errors.md)
> - [Templates, mentions & testing](alerting-templates-mentions.md)
> - [Patterns & troubleshooting](alerting-patterns.md)

## Overview

detectkit's alerting system:
- Checks only recent data (not historical)
- Requires consecutive anomalies (reduces false positives)
- Supports multiple channels (Mattermost, Slack, Telegram, Email, Discord,
  Microsoft Teams, Google Chat, ntfy, generic webhook)
- Filters by detector agreement and direction
- Customizable templates
- @mentions for users and groups (channel-agnostic)

## How Alerting Works

### Alert Flow

```
1. Detection Step
   └─> Detects anomalies in recent data

2. Alert Step
   ├─> Load the most recent detection results
   ├─> Per timestamp: check the quorum —
   │   at least min_detectors anomalies matching the direction policy
   ├─> Require consecutive_anomalies quorum points,
   │   each exactly one interval apart (a grid gap breaks the chain)
   └─> Send alert through configured channels
```

### Key Concepts

**Quorum**: at a given timestamp, the set of anomalous detections that
match the `direction` policy. A timestamp counts toward an alert only
when at least `min_detectors` detections qualify. See
[Alert Filtering](#alert-filtering) for the exact rules per direction.

**Consecutive Anomalies**: the latest `consecutive_anomalies` timestamps
must each satisfy the quorum AND be exactly one metric interval apart.

**Example** with `consecutive_anomalies: 3` (10-min interval):
```
10:00 Quorum ✓
10:10 Quorum ✓
10:20 Quorum ✓  → Alert sent!
10:30 Normal ✗  → chain reset
```

A gap in the detection grid (missing detection row) breaks the chain:
```
10:00 Quorum ✓
10:10 (no detection row)
10:20 Quorum ✓
10:30 Quorum ✓  → only 2 consecutive points, no alert
```

**Recent Data Only**: Alerts check only the most recent points, not historical data.

## Basic Configuration

### Minimal Setup

```yaml
name: api_response_time
interval: 5min
query: "..."

detectors:
  - type: mad
    params:
      threshold: 3.0

# Enable alerting
alerting:
  enabled: true
  channels:
    - mattermost_ops
```

This uses defaults:
- `consecutive_anomalies: 3` - Requires 3 consecutive anomalous points
- `min_detectors: 1` - One detector is enough
- `direction: "same"` - The detectors forming the quorum must agree on one direction
- `alert_cooldown: null` - No cooldown: a persisting anomaly re-alerts on every `dtk run` (set a cooldown for production metrics)

### Complete Configuration

```yaml
alerting:
  enabled: true                  # Enable/disable alerting
  timezone: "Europe/Moscow"      # Display timezone (default: UTC)

  # Channels
  channels:
    - mattermost_ops
    - slack_critical
    - email_team

  # Dashboard / runbook links
  dashboard_url: https://grafana.ops/d/api-errors   # clickable title / link / button
  links:                                            # extra "label: url" links
    Runbook: https://runbooks.ops/api-errors

  # Filtering
  min_detectors: 1               # Detectors that must satisfy the quorum per point
  direction: "same"              # "same", "any", "up", "down"
  consecutive_anomalies: 3       # Consecutive quorum points required

  # Cooldown (default null = re-alert on EVERY run while anomaly persists)
  alert_cooldown: "2h"

  # Special alerts
  no_data_alert: false           # Alert on missing data

  # Custom templates
  template_single: null          # Used when consecutive_count <= 1
  template_consecutive: null     # Used for streaks; each falls back to the other
```

## Alert Filtering

The three conditions combine into one contract:

1. At every timestamp, detections from all detectors are grouped together.
2. A timestamp satisfies the **quorum** when at least `min_detectors`
   anomalies match the `direction` policy.
3. An alert fires when the latest `consecutive_anomalies` timestamps each
   satisfy the quorum AND sit on a contiguous interval grid (each point
   exactly one metric interval after the previous — gaps break the chain).

An optional fourth rule — the [fraction-based alert
window](#fraction-based-alert-window-optional) — can also fire an alert on
its own; it is OR-ed with the consecutive rule above.

### Consecutive Anomalies

Require N consecutive quorum-satisfying points before alerting.

```yaml
alerting:
  consecutive_anomalies: 1   # Alert immediately (use with caution)
  consecutive_anomalies: 3   # Alert after 3 consecutive (recommended)
  consecutive_anomalies: 5   # Alert after 5 consecutive (conservative)
```

The points must be **grid-adjacent**: a missing detection row between two
anomalies (e.g. a day without runs, or a detector `start_time` boundary)
breaks the chain — anomalies separated by gaps are never counted as
consecutive.

**Use cases**:
- `1` - Critical metrics (errors should be 0)
- `3` - Standard (good balance)
- `5+` - Noisy metrics or high false-positive cost

### Fraction-Based Alert Window (Optional)

A real incident sometimes **flaps** — mostly anomalous, but with an
occasional normal-looking point mixed in. A pure `consecutive_anomalies`
chain breaks on that one clean point and never reaches threshold, silently
swallowing an ongoing incident. `anomaly_window` + `min_anomaly_share` add a
second rule that looks at a **trailing window's share** instead of requiring
an unbroken streak:

```yaml
alerting:
  consecutive_anomalies: 3   # still evaluated — either rule can fire
  anomaly_window: "30min"    # duration string or seconds, resolved via the interval
  min_anomaly_share: 0.3     # fire once >= 30% of the window's points meet quorum
```

The fields must be set **together**. The rule fires when **both** hold:

1. the **latest point** itself meets the quorum (so a stale window with a
   clean tail never fires), **and**
2. at least `min_anomaly_share` of the trailing `anomaly_window` grid points
   also meet the quorum.

It is **OR-ed** with `consecutive_anomalies` — either rule can fire an alert.
If both would fire on the same point, the message leads with the
consecutive-streak story (it is the more informative one to read).

Missing/no-data grid slots inside the window count only in the
**denominator** — an outage makes the fraction rule *harder* to fire, never
easier (a separate [`no_data_alert`](alerting-no-data-errors.md) covers
outages on its own).

**Motivation**: Yandex's production incident-response write-up
([habr.com/ru/companies/yandex/articles/1035520/](https://habr.com/ru/companies/yandex/articles/1035520/))
reports the anomaly window as their single most effective false-positive fix.
It also fixes a real gap in a pure `consecutive_anomalies` chain: one normal
point inside an otherwise-flapping incident resets the streak counter to
zero, so a real, ongoing incident can go unreported indefinitely.

> **Advanced.** A window shorter than 2 metric intervals is rejected at
> config load (it would resolve to a single grid point and fire on any lone
> anomaly, ignoring the share threshold). The onset reported for a
> share-fired alert is bounded by the window itself — it can't look further
> back than `anomaly_window`, unlike a consecutive-streak alert's fully
> resolved onset. Similarly, the recovery message's "Incident lasted …" line
> reconstructs a *contiguous* anomalous run, so a scattered (flapping)
> incident that fired by share may report a shorter duration than the
> incident's full extent, or omit it. Both [`dtk tune`](tuning.md)'s cockpit
> and [`dtk autotune`](autotuning.md) now tune this pair: supervised autotune
> runs a 2-D sweep of `anomaly_window` × `min_anomaly_share` OR-ed with the
> chosen `consecutive_anomalies` rule, adopted only on a strictly better
> score, and the cockpit has always-visible anomaly-window / min-share rail
> controls with live replay of the same OR-ed rule.

### Direction Policy

Controls which anomalies count toward the quorum.

```yaml
alerting:
  direction: "same"   # Quorum must agree on ONE direction (default)
  direction: "any"    # Every anomaly counts, regardless of direction
  direction: "up"     # Only anomalies above the interval count
  direction: "down"   # Only anomalies below the interval count
```

- **`"up"` / `"down"`**: only anomalies in that direction count toward
  `min_detectors`. Detectors firing the other way are ignored — they
  neither help nor block the quorum.
- **`"any"`**: every anomaly counts; one up-anomaly plus one
  down-anomaly together satisfy `min_detectors: 2`.
- **`"same"`** (default): at the latest point, at least `min_detectors`
  detectors must agree on ONE direction. Up- and down-anomalies are
  counted separately — disagreement is not consensus. If both directions
  independently reach quorum, the side with more detectors wins; ties go
  to the more severe side. The winning direction is then **locked for
  the whole consecutive chain**: every older point must satisfy the
  quorum in that same direction.

**Use cases**:
- `"same"` - Multiple detectors (reduce false positives, default)
- `"any"` - Most single-detector metrics (any deviation matters)
- `"up"` - CPU usage, error rates (high is bad, low is good)
- `"down"` - Cache hit rate, uptime (low is bad, high is good)

### Multiple Detector Agreement

`min_detectors` is how many detectors must satisfy the direction policy
at **every** point in the consecutive chain:

```yaml
detectors:
  - type: mad
    params:
      threshold: 3.0
  - type: zscore
    params:
      threshold: 3.0

alerting:
  min_detectors: 1  # One qualifying detector per point is enough
  min_detectors: 2  # Both detectors must qualify at each point
```

**Use cases**:
- `1` - High recall (catch more anomalies, some false positives)
- `N` (all) - High precision (fewer false positives, may miss some)

### Which detectors a block listens to (`detectors`)

Detectors belong to the metric, and by default every `alerting` block forms its quorum
over all of them. To route detectors to different people, give a block a `detectors`
list: detector types, or 0-based positions in `detectors:` when two share a type.

```yaml
detectors:
  - type: mad                     # the statistical band
  - type: manual_bounds           # a hard floor
    params: {lower_bound: 30}

alerting:
  - channels: [team_chat]         # the band pages the team
    detectors: [mad]
    direction: down
    consecutive_anomalies: 2
  - channels: [oncall]            # the floor pages on-call
    detectors: [manual_bounds]    # or [1]
    direction: down
    consecutive_anomalies: 1
```

Without the lists, `min_detectors: 1` lets either detector fire either block, so both
channels get both conditions. The scope applies everywhere the block is judged: the
alert, its streak, recovery (a detector outside the scope that still breaches doesn't
hold the block open), `dtk run --report`, `dtk ui` and the anomaly events. A config is
refused at load when an entry names no detector, a type matches two (use positions), or
fewer detectors are listed than `min_detectors`. Setting the list changes that block's
`alert_config_id`, so its alert state (cooldown, last alert) starts fresh. Unset blocks
keep their ids.

### Worked Examples

Two detectors A and B, `min_detectors: 2`, both anomalous at the latest
point:

| `direction` | A says | B says | Result |
|---|---|---|---|
| `same` | up | down | **No alert** — disagreement is not consensus |
| `same` | up | up | Quorum met; direction "up" locked for the chain |
| `up` | up | down | **No quorum** — only one "up" anomaly, needs 2 ups |
| `up` | up | up | Quorum met |
| `down` | up | up | **No quorum** — "up" anomalies are ignored, never blocking |
| `any` | up | down | Quorum met — every anomaly counts |

### Alert Payload

The message is built from the **highest-severity** detection of the
latest quorum (ties broken by detector name, so the choice is
deterministic): value, confidence interval and timestamp come from that
record. For multi-detector alerts, `{detector_name}` renders as
`"N detectors"`, `{severity}` is the maximum across the quorum, and
per-detector metadata is included.

### Grouping alerts by lineage (optional)

When several metrics of one [lineage](configuration-metrics.md#lineage-object-optional)
family break together (a total and its slices), you normally get one message each.
With grouping on, each channel gets **one** message per family per run, led by the
total, with the other members listed beneath it. Off by default: without the project
setting every alert goes out at decision time, exactly as before.

```yaml
# detectkit_project.yml
correlation:
  alert_grouping:
    window: 30min     # a resolved incident stays joinable this long
    max_open: 24h     # an incident with no member activity this long closes silently
```

```yaml
# metrics/purchases.yml, metrics/purchases__provider_a.yml, ...
lineage: {measure: purchases_completed}                         # the total
---
lineage: {measure: purchases_completed, slice: {provider: a}}   # a slice
alert_grouping: false                                           # optional opt-out
```

The message body of a grouped alert (lead first, then the section):

```
Value 940.0
Expected [1100.00, 1500.00]

Also alerting
• purchases__provider_a (provider=a) — 120.0 · -80% · 40m
• purchases__provider_b (provider=b) — 300.0 · -45% · 40m
```

Rules:
- A metric is grouped when it declares `lineage`, has not set `alert_grouping: false`,
  and its family has another such enabled metric in the project. A ratio groups with
  its numerator's family.
- Only anomaly alerts and their recoveries group (recoveries as "Also recovered").
  No-data and error alerts never do.
- Decisions, cooldown, recovery, `detector_id` / `alert_config_id` and reports are
  unchanged; only dispatch changes. A group of one is the member's own message.
- The lead is the family total, else the shallowest slice that fired, then the highest
  severity, then the name. Mentions are the union of the members'.
- A slice routed to a channel the total does not reach still alerts alone there.
- Grouped alerts are delivered after the last metric of the run (also when the run
  aborts), so a long run delays them by up to its duration. Each member's alert state
  is stamped then, only for members whose message was delivered (at-least-once).
- Custom templates place the section with `{also_lines}` or `{also_block}` (also
  `{also_title}`, `{also_count}`, `{group_family}`); a template without them gets the
  section appended.
- Webhook `format: json` adds a `group` object; `format: alertmanager` sends every
  member as its own alert in `alerts[]` with `groupLabels: {lineage_family}` and a
  `groupKey` ending `/lineage/<family>`; each member keeps its own fingerprint.
- `dtk run --json` adds `alerts_folded` per metric, `totals.alerts_folded`, an
  `alert_groups` list and an `incidents` list (see the
  [CLI reference](../reference/cli.md#--json-flag)).

#### Incidents across runs

A family's grouped alerts on one channel are followed across runs as an **incident**
(stored in `_dtk_incident_state`, created only when grouping is on):

- The first grouped message **opens** it. That message is exactly the one above.
- A member that fires in a **later run**, while the incident is open or up to
  `window` after it resolved, **joins** it. Each run sends at most one short
  follow-up per incident, and its section title names the incident:

  ```
  Joins the open purchases_completed incident led by purchases (since 2026-12-10 14:10 UTC)
  • purchases__provider_b (provider=b) — 300.0 · -45% · 20m
  ```

  A `--select` of one slice still joins its family's incident.
- **Member recoveries are silent.** When the last member recovers, **one** incident
  recovery goes out ("Incident resolved · lasted 2h 10m · 3 metrics: …"), if the
  incident lead's alerting block sets `notify_on_recovery`. With grouping on, a grouped
  member's recovery is evaluated even when its own block doesn't set
  `notify_on_recovery`, so the incident knows who is still anomalous.
- An incident with no member activity for `max_open` closes as `expired`, with no
  message (for example, a member deleted mid-incident).
- Two concurrent `dtk run` processes take a per-family lock (`incident:<family>` in
  `_dtk_tasks`), so one opens the incident and the other joins it.
- `dtk clean` removes a purged metric from its incidents.

### Combined Filtering Example

```yaml
detectors:
  - type: mad
    params:
      threshold: 3.0
  - type: zscore
    params:
      threshold: 2.5

alerting:
  min_detectors: 2          # Both must qualify at each point
  direction: "same"         # ...and agree on one direction
  consecutive_anomalies: 3  # ...for 3 grid-adjacent points
```

This creates a **very conservative** alert:
- Both detectors must report an anomaly
- Both must fire in the same direction (both "up" or both "down")
- That must hold for 3 consecutive, gap-free points

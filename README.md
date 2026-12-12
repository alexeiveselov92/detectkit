<a href="https://dtk.pipelab.dev">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/detectkit-lockup-dark.svg">
    <img src="assets/detectkit-lockup.svg" alt="detectkit" width="260">
  </picture>
</a>

[![PyPI version](https://img.shields.io/pypi/v/detectkit.svg)](https://pypi.org/project/detectkit/)
[![Python](https://img.shields.io/pypi/pyversions/detectkit.svg)](https://pypi.org/project/detectkit/)
[![Docs & playground](https://img.shields.io/badge/docs-dtk.pipelab.dev-d15b36)](https://dtk.pipelab.dev)

**Metric monitoring with automatic anomaly detection.**

[`detectkit`](https://dtk.pipelab.dev) is a Python library for data analysts and engineers to monitor time-series metrics with automatic anomaly detection and alerting. dbt-like project structure and CLI.

**Website, docs & live playground → [dtk.pipelab.dev](https://dtk.pipelab.dev)**

## Features

- **Pure numpy arrays** — no pandas dependency in core logic
- **Statistical detectors** — Z-Score, MAD, IQR, Manual Bounds, and a prediction-based Autoreg (AR) detector for fast-moving, non-seasonal metrics
- **Trend & seasonality handling** — seasonality grouping, recency weighting (`half_life`), robust linear detrending for slowly drifting metrics
- **Multi-channel alerting** — Mattermost, Slack, Telegram, Email, Discord, Microsoft Teams, Google Chat, ntfy, Webhook (incl. a Rocket.Chat recipe)
- **@mentions** — tag users/groups in alerts, each channel formats natively
- **Alert lifecycle** — consecutive anomalies, fraction-of-window rule (`anomaly_window` + `min_anomaly_share`), cooldown, recovery notifications, no-data alerts
- **Project-level error alerts** — catch DB outages and pipeline crashes once per run
- **Database agnostic** — ClickHouse, PostgreSQL, MySQL/MariaDB, DuckDB (no server needed, incl. MotherDuck cloud paths), SQLite (WAL local state, no extra); Snowflake, BigQuery and Trino as hybrid-mode sources
- **Hybrid mode** — read metric SQL from a billed-per-query warehouse while all pipeline state lives in a cheap local database
- **Idempotent** — resume from interruptions, no duplicate processing
- **CLI** — `dtk init`, `dtk run --select`, `dtk unlock`, `dtk clean`, tag-based selectors
- **Works with any AI agent** — `dtk mcp` serves the detectkit guides for the installed version plus your project's live state to Claude Code, Codex, Cursor, VS Code / Copilot, Gemini CLI or any MCP client, so an agent can set up the project, write and tune metrics, and explain what fired

## Installation

```bash
pip install detectkit
```

With database drivers:

```bash
pip install detectkit[clickhouse]   # ClickHouse
# SQLite needs no extra: type: sqlite uses the standard library
pip install detectkit[duckdb]       # DuckDB - single file, no server (also MotherDuck md: paths)
pip install detectkit[snowflake]    # Snowflake - source-only (hybrid mode)
pip install detectkit[bigquery]     # BigQuery - source-only (hybrid mode)
pip install detectkit[trino]        # Trino - source-only (hybrid mode)
pip install detectkit[all-db]       # All databases
```

## Quick Start

### CLI (Recommended)

```bash
# Create project
dtk init my_monitoring
cd my_monitoring

# Optional: connect your AI agent (any MCP client; needs detectkit[mcp])
claude mcp add detectkit -- dtk mcp     # or: dtk mcp --print-config

# Configure database in profiles.yml, then:
dtk run --select cpu_usage
dtk run --select tag:critical
dtk run --select cpu_usage --steps load,detect
dtk run --select cpu_usage --from 2024-01-01

# Clear a stuck lock left by a crashed run (e.g. DB restarted mid-run)
dtk unlock --select cpu_usage

# Prune data orphaned by config edits (dry-run; add --execute to apply)
dtk clean --select cpu_usage
```

### Metric Configuration

```yaml
# metrics/api_errors.yml
name: api_error_rate
interval: "5min"

query: |
  SELECT
    toStartOfInterval(timestamp, INTERVAL 5 MINUTE) AS timestamp,
    countIf(status_code >= 500) / count() * 100 AS value
  FROM http_requests
  WHERE timestamp >= '{{ dtk_start_time }}' AND timestamp < '{{ dtk_end_time }}'
  GROUP BY timestamp ORDER BY timestamp

detectors:
  - type: mad
    params:
      threshold: 3.0                 # in sigma-equivalents
      window_size: 2016              # 7 days of 5-min points
      window_weights: exponential    # optional: favor recent data
      half_life: "1d"                # weight halves every day of age

alerting:
  enabled: true
  channels: [mattermost_ops]
  consecutive_anomalies: 3
  direction: "up"
  mentions: [oncall_engineer, here]
  alert_cooldown: "30min"
  notify_on_recovery: true
  suppress_until: "2026-04-11 18:00:00"  # Suppress alerts until this UTC time
```

### Python API

```python
import numpy as np
from detectkit.detectors.statistical import ZScoreDetector

detector = ZScoreDetector(threshold=3.0, window_size=100)
results = detector.detect({
    'timestamp': np.array([...], dtype='datetime64[ms]'),
    'value': np.array([1.0, 2.0, 1.5, 10.0, 1.8]),
})

for r in results:
    if r.is_anomaly:
        print(f"Anomaly at {r.timestamp}: {r.value}")
```

## AI & automation

- **[Connect your AI agent](docs/getting-started/ai-agents.md)** (`dtk mcp`) — a
  read-only [Model Context Protocol](https://modelcontextprotocol.io) server for
  Claude Code, Codex, Cursor, VS Code / Copilot, Gemini CLI or any MCP client. The
  agent reads the detectkit guides for the installed version (they never go stale)
  and the project's metric configs, loaded data, detector results, replayed alert
  history and autotune runs — no write access to the pipeline. Every tool:
  [MCP guide](docs/guides/mcp.md).
- **[Hosted platform](docs/guides/hosted-platform.md)** (`dtk serve`) — the same
  read-only tools over HTTP for a whole team: several projects behind a company MCP
  gateway, with a container image.
- **[GitHub Action](docs/guides/github-action.md)** — a composite action that
  runs `dtk run`/`autotune`/`clean` as a CI check or scheduled job and gates
  on detectkit's own exit-code contract, with the `--json` run summary wired
  to step outputs.

## Documentation

- **[dtk.pipelab.dev](https://dtk.pipelab.dev)** — full docs site, guides, reference, and a live in-browser playground
- [Getting Started](docs/getting-started/quickstart.md) — 5-minute quickstart
- [Configuration Guide](docs/guides/configuration.md) — all config options
- [Detectors Guide](docs/guides/detectors.md) — choosing the right detector
- [Alerting Guide](docs/guides/alerting.md) — channels, mentions, cooldown, recovery
- [Reading Alerts](docs/guides/reading-alerts.md) — what a received alert means (for stakeholders)
- [Connect your AI agent](docs/getting-started/ai-agents.md) — set up any MCP client with `dtk mcp`
- [MCP Guide](docs/guides/mcp.md) — every `dtk mcp` tool and the read-only guarantees
- [Hosted Platform Guide](docs/guides/hosted-platform.md) — `dtk serve` behind an MCP gateway
- [GitHub Action Guide](docs/guides/github-action.md) — run the pipeline in CI
- [CLI Reference](docs/reference/cli.md) — command-line documentation
- [Examples](docs/examples/) — real-world monitoring scenarios
- [Changelog](CHANGELOG.md) — version history

## Requirements

- Python 3.10+
- numpy >= 1.24.0
- pydantic >= 2.0.0
- click >= 8.0
- PyYAML >= 6.0
- Jinja2 >= 3.0

## License

MIT License — see [LICENSE](LICENSE) for details.

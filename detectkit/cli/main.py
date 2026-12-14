"""
Main CLI entry point for detectkit.

Provides dbt-like commands:
- dtk init <project_name>
- dtk run --select <selector>
"""

from pathlib import Path

import click

from detectkit import __version__

# `dtk init-claude` was removed in v0.100.0 (RFC 0005 phase 3). The name stays, hidden,
# so an old script gets this pointer and a usage-error exit instead of "No such command".
INIT_CLAUDE_REMOVED = (
    "dtk init-claude was removed in detectkit 0.100.0. Agents now read the detectkit "
    "guides live from `dtk mcp`, in any MCP client and always for the installed version:\n"
    "  claude mcp add detectkit -- dtk mcp      (Claude Code)\n"
    "  dtk mcp --print-config                   (the entry for any other client)\n"
    "Files it wrote earlier are yours and stay where they are. Once `dtk mcp` is "
    "connected, you can delete .claude/rules/detectkit/, the .claude/skills/dtk-* folders "
    "and the block between the BEGIN detectkit / END detectkit markers in CLAUDE.md.\n"
    "See https://dtk.pipelab.dev/getting-started/ai-agents/"
)


@click.group()
@click.version_option(version=__version__, prog_name="detectkit")
def cli():
    """
    detectkit - Metric monitoring with automatic anomaly detection.

    A dbt-like tool for monitoring time-series metrics with anomaly detection
    and alerting.

    Examples:
        dtk init my_project
        dtk run --select cpu_usage
        dtk run --select tag:critical --steps load,detect
    """
    pass


@cli.command()
@click.argument("project_name")
@click.option(
    "--target-dir",
    "-d",
    default=".",
    help="Directory to create project in (default: current directory)",
)
@click.option(
    "--db-type",
    type=click.Choice(["clickhouse", "postgres", "mysql", "mariadb", "duckdb", "sqlite"]),
    default="clickhouse",
    show_default=True,
    help="Database backend to scaffold the dev/prod profiles and example query for.",
)
def init(project_name: str, target_dir: str, db_type: str):
    """
    Initialize a new detectkit project.

    Creates project structure with configuration files and directories:
    - detectkit_project.yml (project config)
    - profiles.yml (database connections — for the chosen --db-type)
    - metrics/ (metric definitions)
    - sql/ (SQL queries)

    Example:
        dtk init my_monitoring_project
        dtk init analytics --target-dir /opt/projects
        dtk init my_project --db-type postgres
        dtk init demo --db-type duckdb   # zero setup: runs as is
    """
    from detectkit.cli.commands.init import run_init

    run_init(project_name, target_dir, db_type=db_type)


@cli.command(
    name="init-claude",
    hidden=True,
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.pass_context
def init_claude(ctx: click.Context) -> None:
    """Removed (RFC 0005): connect your agent to ``dtk mcp`` instead."""
    click.echo(INIT_CLAUDE_REMOVED, err=True)
    ctx.exit(2)


@cli.command()
@click.option(
    "--select",
    "-s",
    help="Selector for metrics to run (metric name, path, or tag)",
    required=True,
)
@click.option(
    "--exclude",
    "-e",
    help="Selector for metrics to exclude (metric name, path, or tag)",
)
@click.option(
    "--steps",
    default="load,detect,alert",
    help="Pipeline steps to execute (default: load,detect,alert)",
)
@click.option(
    "--from",
    "from_date",
    help="Start date for data loading (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)",
)
@click.option(
    "--to",
    "to_date",
    help="End date for data loading (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)",
)
@click.option(
    "--full-refresh",
    is_flag=True,
    help="Delete all existing data and reload from scratch",
)
@click.option(
    "--force",
    is_flag=True,
    help="Ignore task locks (use with caution)",
)
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
@click.option(
    "--report",
    "report_path",
    is_flag=False,
    flag_value="",
    default=None,
    help=(
        "After the run, emit a self-contained HTML report per metric "
        "(values, confidence bands, anomalies, and alerts). Optional value: "
        "an output file or directory; defaults to reports/<metric>.html."
    ),
)
@click.option(
    "--json",
    "json_output",
    is_flag=True,
    help="Emit a machine-readable JSON run summary on stdout (all human output moves to stderr).",
)
def run(
    select: str,
    exclude: str,
    steps: str,
    from_date: str,
    to_date: str,
    full_refresh: bool,
    force: bool,
    profile: str,
    report_path: str,
    json_output: bool,
):
    """
    Run metric processing pipeline.

    Select metrics to process using --select:
    - Metric name: --select cpu_usage
    - Path pattern: --select metrics/critical/*.yml
    - Tag: --select tag:critical

    Control pipeline steps with --steps:
    - All steps: --steps load,detect,alert (default)
    - Load only: --steps load
    - Detect and alert: --steps detect,alert

    Examples:
        # Run all steps for single metric
        dtk run --select cpu_usage

        # Load data only for multiple metrics
        dtk run --select "tag:critical" --steps load

        # Reload data from specific date
        dtk run --select cpu_usage --from 2024-01-01

        # Full refresh (delete and reload all data)
        dtk run --select cpu_usage --full-refresh

        # Force run (ignore locks)
        dtk run --select cpu_usage --force
    """
    from detectkit.cli.commands.run import run_command

    rc = run_command(
        select=select,
        exclude=exclude,
        steps=steps,
        from_date=from_date,
        to_date=to_date,
        full_refresh=full_refresh,
        force=force,
        profile=profile,
        report_path=report_path,
        json_output=json_output,
    )
    if rc:
        raise SystemExit(rc)


@cli.command()
@click.option(
    "--select",
    "-s",
    help="Selector for metrics to tune (metric name, path, or tag)",
    required=True,
)
@click.option(
    "--incidents",
    "incidents_path",
    type=click.Path(),
    help="Canonical labels file (or incidents/<metric>/ dir) marking real incidents",
)
@click.option(
    "--scoring",
    "scoring_override",
    help="Optimization target: mcc (default), f1, f_beta, balanced_accuracy, roc_auc, "
    "pr_auc, event_f1",
)
@click.option(
    "--from",
    "from_date",
    help="Training span start (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)",
)
@click.option(
    "--to",
    "to_date",
    help="Training span end (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)",
)
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
@click.option(
    "--force",
    is_flag=True,
    help="Ignore the pipeline lock (use with caution)",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Run the search but persist nothing and write no config",
)
@click.option(
    "--engine",
    type=click.Choice(["auto", "search", "profile"]),
    default=None,
    help="auto (the default: profile without labels, search with labels), search (grid + "
    "cross-validation) or profile (label-free keys, a baseline-seasonality recipe, a "
    "threshold calibrated to an alert budget); overrides the metric's autotune.engine",
)
@click.option(
    "--report",
    "report_path",
    is_flag=False,
    flag_value="",
    default=None,
    help=(
        "After tuning, emit a self-contained HTML report for the winning "
        "config (values, confidence bands, anomalies, alerts). Optional value: "
        "an output file or directory; defaults to reports/<metric>__tuned_<id>.html."
    ),
)
def autotune(
    select: str,
    incidents_path: str,
    scoring_override: str,
    from_date: str,
    to_date: str,
    profile: str,
    force: bool,
    dry_run: bool,
    report_path: str,
    engine: str | None,
):
    """
    Automatically configure a metric's anomaly detector.

    Loads the metric's datapoints and (optionally) labeled incidents, then
    searches seasonality, detector type, hyperparameters and history window —
    cross-validating each choice — and writes a ready-to-run, fully annotated
    tuned config named <metric>__tuned_<id>. Each run is recorded in
    _dtk_autotune_runs.

    Mark real incidents for supervised tuning via --incidents (a labels file or
    the incidents/<metric>/ dir); without it, tuning falls back to an unsupervised
    objective. Incidents marked in `dtk tune` (Label mode) are auto-discovered from
    incidents/<metric>/, so no flag is needed after labeling there.

    Examples:
        # Supervised tuning against labeled incidents
        dtk autotune --select checkout_errors --incidents incidents/checkout.yml

        # Unsupervised (no labels), or auto-pick incidents/checkout_errors/ if present
        dtk autotune --select checkout_errors

        # Search only, change nothing
        dtk autotune --select checkout_errors --dry-run

        # The label-free profile engine (RFC 0003)
        dtk autotune --select checkout_errors --engine profile
    """
    from detectkit.cli.commands.autotune import run_autotune

    rc = run_autotune(
        select=select,
        incidents_path=incidents_path,
        scoring_override=scoring_override,
        from_date=from_date,
        to_date=to_date,
        profile=profile,
        force=force,
        dry_run=dry_run,
        report_path=report_path,
        engine=engine,
    )
    if rc:
        raise SystemExit(rc)


@cli.command()
@click.option(
    "--select",
    "-s",
    default="*",
    show_default=True,
    help="Selector for the metrics the UI covers (metric name, path, or tag)",
)
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
@click.option(
    "--window",
    default="30d",
    show_default=True,
    help="Initial window preset: 24h, 7d, 30d, 90d, or all",
)
@click.option(
    "--no-open",
    is_flag=True,
    help="Don't auto-open the browser (just print the local URL)",
)
def ui(select: str, profile: str, window: str, no_open: bool) -> None:
    """
    Open the project-level monitoring cockpit.

    A localhost web UI over the already-persisted _dtk_* tables: an overview
    of every selected metric's alerting behavior (how often alerts fire, per
    metric / per tag / per metrics/ folder), a per-metric detail view (the
    existing HTML report in an iframe), and a pipeline control panel that runs
    `dtk run` / `dtk autotune` / `dtk unlock` / `dtk tune` as subprocesses —
    exactly as if typed at a terminal. Alert counts are replayed from stored
    detections, so the numbers match what the pipeline would actually have
    alerted.

    Takes no pipeline lock itself; spawned commands take their own lock.
    Selector semantics match `dtk run`.

    Examples:
        # Cover every metric, starting on the last 30 days
        dtk ui

        # Only metrics tagged critical, starting on the last 7 days
        dtk ui --select "tag:critical" --window 7d

        # Don't auto-open the browser
        dtk ui --no-open
    """
    from detectkit.cli.commands.ui import run_ui

    run_ui(select=select, profile=profile, window=window, no_open=no_open)


@cli.command()
@click.option(
    "--select",
    "-s",
    help="Selector for the single metric to tune (metric name, path, or tag)",
    required=True,
)
@click.option(
    "--from",
    "from_date",
    help="Window start (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)",
)
@click.option(
    "--to",
    "to_date",
    help="Window end (YYYY-MM-DD or YYYY-MM-DD HH:MM:SS)",
)
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
@click.option(
    "--no-serve",
    is_flag=True,
    help="Write a static, read-only tuner HTML file and exit instead of serving (no write-back)",
)
@click.option(
    "--no-open",
    is_flag=True,
    help="Don't auto-open the browser (just print the local URL)",
)
def tune(
    select: str,
    from_date: str,
    to_date: str,
    profile: str,
    no_serve: bool,
    no_open: bool,
) -> None:
    """
    Interactively tune a metric's detector on its real data, then write it back.

    The manual, human-in-the-loop sibling of `dtk autotune`: opens an interactive
    browser view of the metric's persisted series, lets you turn the detector's
    knobs (type, threshold, window, weighting, detrend, smoothing, seasonality)
    and watch the confidence band + flagged anomalies recompute live, then — on a
    click — writes the chosen config back into the metric YAML.

    Safe by construction: the new config is validated before anything is written,
    the previous metric YAML is archived under metrics/.history/<metric>/, and
    only then is the metric overwritten. Takes no pipeline lock (it only edits a
    config file); re-run `dtk run` afterwards to recompute detections.

    Examples:
        # Tune interactively and apply on click
        dtk tune --select checkout_errors

        # Tune over a specific window
        dtk tune --select checkout_errors --from 2026-05-01 --to 2026-06-01

        # Write a static, read-only preview file (no write-back)
        dtk tune --select checkout_errors --no-serve
    """
    from detectkit.cli.commands.tune import run_tune

    run_tune(
        select=select,
        profile=profile,
        from_date=from_date,
        to_date=to_date,
        no_serve=no_serve,
        no_open=no_open,
    )


@cli.command()
@click.argument("metric_name")
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
def test_alert(metric_name: str, profile: str):
    """
    Send test alert for a metric.

    Sends a test alert with mock anomaly data to all configured channels
    for the specified metric. Useful for:
    - Testing alert channel connectivity
    - Verifying message formatting and rendering
    - Previewing custom alert templates

    The test alert uses realistic mock data:
    - Current timestamp
    - Mock anomaly value (0.8532)
    - Mock confidence interval [0.4521, 0.6234]
    - Mock severity (4.52)
    - 3 consecutive anomalies

    Examples:
        # Test alert for single metric
        dtk test-alert cpu_usage

        # Test with specific profile
        dtk test-alert cpu_usage --profile production
    """
    from detectkit.cli.commands.test_alert import run_test_alert

    run_test_alert(metric_name=metric_name, profile=profile)


@cli.command()
@click.option(
    "--select",
    "-s",
    help="Selector for metrics to unlock (metric name, path, or tag)",
    required=True,
)
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
def unlock(select: str, profile: str):
    """
    Clear stale pipeline locks for the selected metric(s).

    Use this to recover from a run that died without releasing its lock
    (e.g. the database restarted mid-run), which would otherwise make
    subsequent runs fail with "Failed to acquire lock ... Use --force".

    Locks also auto-expire after their timeout, so this is only needed to
    clear a stuck lock immediately. Selector semantics match `dtk run`.

    Examples:
        # Unlock a single metric
        dtk unlock --select cpu_usage

        # Unlock everything matching a tag
        dtk unlock --select "tag:critical"
    """
    from detectkit.cli.commands.unlock import run_unlock

    run_unlock(select=select, profile=profile)


@cli.group(invoke_without_command=True)
@click.option("--json", "as_json", is_flag=True, help="Print the families as JSON")
@click.pass_context
def lineage(ctx: click.Context, as_json: bool):
    """
    Show the project's metric families and validate their lineage.

    A metric may declare what it counts (`lineage: {measure, slice}`) or how it is
    derived (`lineage: {ratio: {numerator, denominator}}`). Metrics sharing a measure
    form a family: the total, its slices, the ratios built on it. This command
    reads every metric (never a subset), prints the families and the metrics that
    declare nothing, and checks the lineage the way project load does.
    `dtk lineage check` adds the "looks derived" lint over the stored series.

    Exit code: 0 valid, 1 a lineage error (a duplicate definition, two spellings
    of one slice key, a missing block under `lineage: required`), 2 not in a
    project. Gate automatic metric onboarding on it.

    Examples:
        dtk lineage
        dtk lineage --json
        dtk lineage check
    """
    if ctx.invoked_subcommand is not None:
        return
    from detectkit.cli.commands.lineage import run_lineage

    rc = run_lineage(as_json=as_json)
    if rc:
        raise SystemExit(rc)


@lineage.command("check")
@click.option(
    "--window",
    default="30d",
    show_default=True,
    type=click.Choice(["7d", "30d", "90d", "all"]),
    help="How much stored history to lint",
)
@click.option(
    "--profile", default=None, help="Profile from profiles.yml (default: default_profile)"
)
@click.option("--json", "as_json", is_flag=True, help="Print one JSON summary on stdout")
def lineage_check(window: str, profile: str | None, as_json: bool):
    """
    Validate lineage and flag undeclared pairs that look derived.

    Runs the static check of `dtk lineage`, then reads the stored series of every
    pair of enabled metrics that share a correlation scope, have no lineage
    relation and aren't confirmed independent, and flags the pairs whose numbers
    look structural: one is at most the other at 99 % of points with a stable
    share (a slice), or their seasonal residuals correlate at 0.95 or more. It is
    a net, not a guarantee: a minor slice can look unrelated. Read-only.

    Fix a flag by declaring the lineage, or, once checked, by listing the pair
    under `correlation: {independent: [[a, b]]}` in detectkit_project.yml.

    Exit code: 0 clean, 1 a lineage error, a flagged pair or a database failure,
    2 usage error / not in a project. Without stored state the lint is skipped.

    Examples:
        dtk lineage check
        dtk lineage check --window 90d --json
    """
    from detectkit.cli.commands.lineage import run_lineage_check

    rc = run_lineage_check(window=window, profile=profile, as_json=as_json)
    if rc:
        raise SystemExit(rc)


@cli.command()
@click.option(
    "--window",
    default="30d",
    show_default=True,
    type=click.Choice(["7d", "30d", "90d", "all"]),
    help="How much stored history to learn from",
)
@click.option(
    "--profile", default=None, help="Profile from profiles.yml (default: default_profile)"
)
@click.option("--dry-run", is_flag=True, help="Print the links without writing _dtk_metric_links")
@click.option("--json", "as_json", is_flag=True, help="Print one JSON summary on stdout")
def correlate(window: str, profile: str | None, dry_run: bool, as_json: bool):
    """
    Learn which metrics tend to break together (co-anomaly links).

    For every pair of enabled metrics in one correlation scope and not in one
    lineage family, it tests whether B's anomaly episodes overlap A's more often
    than chance (circular shifts of B's history), and keeps the pairs with at
    least 5 episodes, p < 0.01 and a lift of 2 or more, with the typical lag.
    The result replaces `_dtk_metric_links`. Advisory: `get_related_metrics`
    shows the links; they join anomaly events only under
    `correlation: {learned_links: true}`. Takes no pipeline lock.

    Exit code: 0 success, 1 failure (project, database, no stored data in the
    window), 2 usage error.

    Examples:
        dtk correlate
        dtk correlate --window 90d --dry-run
        dtk correlate --json
    """
    from detectkit.cli.commands.correlate import run_correlate

    rc = run_correlate(window=window, profile=profile, dry_run=dry_run, as_json=as_json)
    if rc:
        raise SystemExit(rc)


@cli.command()
@click.option(
    "--select",
    "-s",
    help="Selector for metrics whose stale detector/alert data to prune (name, path, or tag)",
)
@click.option(
    "--orphaned-metrics",
    is_flag=True,
    help="Purge all data for metrics no longer present in the project (renamed/deleted YAML)",
)
@click.option(
    "--execute",
    is_flag=True,
    help="Actually delete (default: dry-run, only report what would be removed)",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    help="Skip the confirmation prompt (for --orphaned-metrics --execute)",
)
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
def clean(select: str, orphaned_metrics: bool, execute: bool, yes: bool, profile: str):
    """
    Remove internal data that no longer matches the project's YAML configs.

    Over time, editing metrics on production leaves stale rows behind: changing
    a detector parameter (or removing a detector) orphans its old results in
    _dtk_detections, changing an alerting block orphans its state in
    _dtk_alert_states, and renaming/deleting a metric orphans everything under
    its old name. This command finds and removes that drift.

    Both modes default to a dry-run; pass --execute to actually delete.
    Selector semantics match `dtk run`.

    Examples:
        # Prune stale detector/alert data for one metric (dry-run)
        dtk clean --select cpu_usage

        # ...and actually delete it
        dtk clean --select cpu_usage --execute

        # Prune everything matching a tag
        dtk clean --select "tag:critical" --execute

        # Purge metrics that no longer exist in the project
        dtk clean --orphaned-metrics
        dtk clean --orphaned-metrics --execute
    """
    from detectkit.cli.commands.clean import run_clean

    rc = run_clean(
        select=select,
        orphaned_metrics=orphaned_metrics,
        execute=execute,
        yes=yes,
        profile=profile,
    )
    if rc:
        raise SystemExit(rc)


# OSI (Open Semantic Interchange) interop — a self-contained command group
# (`dtk osi import` / `export` / `compile`). Isolated from the load/detect/alert
# pipeline; its module only imports click/yaml at load time (sqlglot stays lazy).
from detectkit.cli.commands.osi import osi as _osi_group  # noqa: E402

cli.add_command(_osi_group)


# MCP (Model Context Protocol) server — a self-contained, READ-ONLY command
# (`dtk mcp`), unlike `dtk osi` a single command rather than a group. Isolated
# from the load/detect/alert pipeline: nothing in load/detect/alert imports
# detectkit.mcp, and this module only imports click at load time — the mcp SDK
# (the optional `[mcp]` extra) and detectkit.mcp.server are imported lazily,
# inside the command body.
@cli.command()
@click.option(
    "--project-dir",
    default=None,
    help=(
        "Project directory (searched upward for detectkit_project.yml). "
        "Default: $DETECTKIT_PROJECT_DIR, else search upward from the current "
        "directory. An MCP client passes no cwd, so at least one of these must "
        "resolve."
    ),
)
@click.option(
    "--select",
    "-s",
    default="*",
    show_default=True,
    help="Selector scoping which metrics the server exposes (metric name, path, or tag)",
)
@click.option(
    "--profile",
    help="Profile to use (default: from project config)",
)
@click.option(
    "--print-config",
    is_flag=True,
    help=(
        "Print the mcpServers JSON that starts this server (absolute paths, so it "
        "works from any client and virtualenv) and exit."
    ),
)
def mcp(project_dir: str | None, select: str, profile: str | None, print_config: bool) -> None:
    """
    Serve a read-only Model Context Protocol (MCP) server over stdio.

    Connects any AI agent (Claude Code, Codex, Cursor, VS Code / Copilot,
    Gemini CLI, ...) to detectkit. It serves the detectkit guides for the
    installed version (list_guides, get_guide, search_guides), the workflows
    as prompts, and validate_metric — these need no project, so the server
    also starts outside one. Inside a project it adds the project's data:
    metric configs, loaded datapoints, detector results,
    replayed alert history, autotune runs, and labeled incidents. Nothing in
    this server writes to the database or the filesystem — no config edits,
    no label writes, no pipeline runs, no schema creation. It never calls
    `ensure_tables()`; a project with no data yet answers tool calls with a
    clear "run `dtk run` first" error instead of creating tables.

    `--select` scopes the whole session: every tool that names a metric
    refuses one outside this set, and list/status tools intersect their own
    selector with it. Needs the `[mcp]` extra: pip install 'detectkit[mcp]'.

    Examples:
        # Expose every metric in the project the current directory is inside
        dtk mcp

        # Scope to one tag, from a project the client doesn't cd into
        dtk mcp --project-dir /opt/monitoring --select "tag:critical"

        # Connect an agent: one line, or the JSON for clients set up by file
        claude mcp add detectkit -- dtk mcp
        codex mcp add detectkit -- dtk mcp
        dtk mcp --print-config
    """
    from detectkit.cli.commands.mcp import print_mcp_config, run_mcp

    if print_config:
        print_mcp_config(project_dir=project_dir, select=select, profile=profile)
        return
    run_mcp(project_dir=project_dir, select=select, profile=profile)


# Hosted platform (`dtk serve`, RFC 0001) — isolated like `dtk mcp`: this module
# imports only click at load time; detectkit.serve and the optional `[serve]`
# extra (the MCP SDK + Uvicorn) are imported inside the command body.
@cli.command()
@click.option(
    "--project",
    "projects",
    multiple=True,
    type=click.Path(file_okay=False, path_type=Path),
    envvar="DTK_SERVE_PROJECTS",
    help=(
        "A project directory to serve (repeatable). Env: DTK_SERVE_PROJECTS, "
        "paths separated by the OS path separator. Default: the current project."
    ),
)
@click.option("--host", default="127.0.0.1", show_default=True, envvar="DTK_SERVE_HOST")
@click.option("--port", default=8000, show_default=True, type=int, envvar="DTK_SERVE_PORT")
@click.option(
    "--profile",
    envvar="DTK_SERVE_PROFILE",
    help="State profile for every project (default: each project's default_profile)",
)
@click.option(
    "--select",
    "-s",
    default="*",
    show_default=True,
    envvar="DTK_SERVE_SELECT",
    help="Selector scoping which metrics each project exposes",
)
@click.option(
    "--identity-header",
    envvar="DTK_SERVE_IDENTITY_HEADER",
    help="Request header carrying the person's identity, set by the gateway",
)
@click.option(
    "--identity-jwt-header",
    envvar="DTK_SERVE_IDENTITY_JWT_HEADER",
    help="Header with the sign-in proxy's signed identity assertion (the browser path), "
    "e.g. Cf-Access-Jwt-Assertion",
)
@click.option(
    "--identity-jwks-url",
    envvar="DTK_SERVE_IDENTITY_JWKS_URL",
    help="Where the proxy publishes the keys that sign the assertion (JWKS, https)",
)
@click.option(
    "--identity-audience",
    envvar="DTK_SERVE_IDENTITY_AUDIENCE",
    help="The audience the assertion must carry (the proxy's id for this app)",
)
@click.option(
    "--identity-issuer",
    envvar="DTK_SERVE_IDENTITY_ISSUER",
    help="The issuer the assertion must carry (optional)",
)
@click.option(
    "--identity-claim",
    default="email",
    show_default=True,
    envvar="DTK_SERVE_IDENTITY_CLAIM",
    help="The assertion claim naming the person",
)
@click.option(
    "--tool-timeout",
    default=60.0,
    show_default=True,
    type=float,
    envvar="DTK_SERVE_TOOL_TIMEOUT",
    help="Seconds a single MCP tool call may take before it returns an error",
)
@click.option(
    "--overview-refresh",
    default=0.0,
    show_default=True,
    type=float,
    envvar="DTK_SERVE_OVERVIEW_REFRESH",
    help="Keep the web overview's rows cached and refreshed every N seconds, so /ui "
    "opens with every row at once (0 = off: the page loads row by row)",
)
@click.option(
    "--overview-windows",
    default="7d",
    show_default=True,
    envvar="DTK_SERVE_OVERVIEW_WINDOWS",
    help="With --overview-refresh: the ranges kept warm all the time, comma-separated "
    "(e.g. 24h,7d,30d). Any other range is cached once somebody opens it",
)
@click.option(
    "--overview-idle",
    default=3600.0,
    show_default=True,
    type=float,
    envvar="DTK_SERVE_OVERVIEW_IDLE",
    help="With --overview-refresh: seconds a range opened on demand stays cached "
    "after its last viewer",
)
@click.option(
    "--overview-max-windows",
    default=8,
    show_default=True,
    type=int,
    envvar="DTK_SERVE_OVERVIEW_MAX_WINDOWS",
    help="With --overview-refresh: how many ranges opened on demand stay cached at once "
    "(the least recently opened goes first)",
)
@click.option(
    "--read-cache-mb",
    default=256,
    show_default=True,
    type=int,
    envvar="DTK_SERVE_READ_CACHE_MB",
    help="Memory per project for answers every viewer shares until the pipeline writes "
    "again (charts, incidents, rows); the least recently used go first (0 = off)",
)
@click.option(
    "--insecure-no-auth",
    is_flag=True,
    help="Skip the bearer check (local trial only; refused on a non-loopback host)",
)
@click.option(
    "--allow-local-state",
    is_flag=True,
    help="Allow a local DuckDB state file (local trial only; it is single-writer)",
)
@click.option(
    "--enable-writes",
    is_flag=True,
    envvar="DTK_SERVE_ENABLE_WRITES",
    help=(
        "Register the write tools (run_pipeline, unlock, clean) and the job/audit "
        "tables. Roles come from DTK_SERVE_EDITORS / _OPERATORS / _ADMINS."
    ),
)
@click.option(
    "--config-writes",
    type=click.Choice(["pr", "local"]),
    envvar="DTK_SERVE_CONFIG_WRITES",
    help=(
        "With --enable-writes, also register the config tools: 'pr' opens a pull "
        "request per change (bot token in DTK_SERVE_GIT_TOKEN), 'local' writes in place"
    ),
)
@click.option("--git-repo", envvar="DTK_SERVE_GIT_REPO", help="OWNER/NAME of the config repo")
@click.option(
    "--git-base",
    envvar="DTK_SERVE_GIT_BASE",
    help="Branch proposals target (default: the repo's default branch)",
)
@click.option(
    "--git-path",
    "git_paths",
    multiple=True,
    envvar="DTK_SERVE_GIT_PATHS",
    help="Repo folder of the project ('folder', or 'project=folder', repeatable)",
)
@click.option(
    "--git-api-url",
    default="https://api.github.com",
    show_default=True,
    envvar="DTK_SERVE_GIT_API_URL",
    help="GitHub API base URL (GitHub Enterprise Server: https://HOST/api/v3)",
)
def serve(
    projects: tuple[Path, ...],
    host: str,
    port: int,
    profile: str | None,
    select: str,
    identity_header: str | None,
    identity_jwt_header: str | None,
    identity_jwks_url: str | None,
    identity_audience: str | None,
    identity_issuer: str | None,
    identity_claim: str,
    tool_timeout: float,
    overview_refresh: float,
    overview_windows: str,
    overview_idle: float,
    overview_max_windows: int,
    read_cache_mb: int,
    insecure_no_auth: bool,
    allow_local_state: bool,
    enable_writes: bool,
    config_writes: str | None,
    git_repo: str | None,
    git_base: str | None,
    git_paths: tuple[str, ...],
    git_api_url: str,
) -> None:
    """
    Serve the hosted platform: an MCP endpoint over HTTP (read-only by default).

    For a company MCP gateway in front: Streamable HTTP at /mcp (stateless, JSON
    responses), guarded by a static bearer the gateway sends (DTK_SERVE_MCP_TOKEN,
    environment only), with the person's identity read from --identity-header.
    Several projects per server; agents call `list_projects` first. GET /health
    takes no auth. Deploy it where only the gateway can reach it.

    The state database must be served (ClickHouse, PostgreSQL, MySQL/MariaDB,
    MotherDuck) — a local DuckDB file is refused. Needs the `[serve]` extra:
    pip install 'detectkit[serve]'.

    --enable-writes adds tools that start real `dtk` jobs (run_pipeline, unlock,
    clean), each checked against the caller's role and written to _dtk_audit_log.
    --config-writes pr adds config proposals: each change becomes a pull request
    on --git-repo, opened by a bot (DTK_SERVE_GIT_TOKEN) naming the requester.

    For browsers, put a sign-in proxy in front and pass --identity-jwt-header with
    --identity-jwks-url and --identity-audience: a request carrying the proxy's
    verified assertion needs no bearer, and the person comes from the assertion.

    Examples:
        DTK_SERVE_MCP_TOKEN=... dtk serve --project /srv/monitoring --host 0.0.0.0

        dtk serve --insecure-no-auth --allow-local-state   # local trial
    """
    from detectkit.cli.commands.serve import run_serve_command

    run_serve_command(
        projects=projects,
        host=host,
        port=port,
        profile=profile,
        select=select,
        identity_header=identity_header,
        identity_jwt_header=identity_jwt_header,
        identity_jwks_url=identity_jwks_url,
        identity_audience=identity_audience,
        identity_issuer=identity_issuer,
        identity_claim=identity_claim,
        tool_timeout=tool_timeout,
        overview_refresh=overview_refresh,
        overview_windows=tuple(w.strip() for w in overview_windows.split(",") if w.strip()),
        overview_idle=overview_idle,
        overview_max_windows=overview_max_windows,
        read_cache_mb=read_cache_mb,
        insecure_no_auth=insecure_no_auth,
        allow_local_state=allow_local_state,
        enable_writes=enable_writes,
        config_writes=config_writes,
        git_repo=git_repo,
        git_base=git_base,
        git_paths=git_paths,
        git_api_url=git_api_url,
    )


if __name__ == "__main__":
    cli()

"""
Internal table models for detectk.

Defines schemas for internal tables:
- _dtk_datapoints: Metric data points
- _dtk_detections: Anomaly detections
- _dtk_tasks: Task status and locking
- _dtk_metrics: Metric configuration metadata (informational)
"""

from detectkit.core.models import ColumnDefinition, TableModel


def get_datapoints_table_model() -> TableModel:
    """
    Get TableModel for _dtk_datapoints table.

    Schema:
        - metric_name: Metric identifier
        - timestamp: Data point timestamp (UTC, millisecond precision)
        - value: Metric value (nullable for missing data)
        - seasonality_data: JSON with seasonality components (hour, day_of_week, etc.)
        - interval_seconds: Interval in seconds
        - seasonality_columns: Comma-separated list of seasonality columns used
        - created_at: When record was created (UTC, millisecond precision)

    Primary Key: (metric_name, timestamp)
    """
    return TableModel(
        columns=[
            ColumnDefinition("metric_name", "String"),
            ColumnDefinition("timestamp", "DateTime64(3, 'UTC')"),
            ColumnDefinition("value", "Nullable(Float64)", nullable=True),
            ColumnDefinition("seasonality_data", "String"),
            ColumnDefinition("interval_seconds", "Int32"),
            ColumnDefinition("seasonality_columns", "String"),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["metric_name", "timestamp"],
        engine="ReplacingMergeTree(created_at)",
        order_by=["metric_name", "timestamp"],
        version_column="created_at",
    )


def get_detections_table_model() -> TableModel:
    """
    Get TableModel for _dtk_detections table.

    Schema:
        - metric_name: Metric identifier
        - detector_id: Detector identifier (hash of class + params)
        - detector_name: Detector class name (e.g., "MADDetector", "ZScoreDetector")
        - timestamp: Detection timestamp (UTC, millisecond precision)
        - is_anomaly: Whether point is anomalous
        - confidence_lower: Lower confidence bound
        - confidence_upper: Upper confidence bound
        - value: Actual metric value (ALWAYS original value)
        - processed_value: Value analyzed by detector (may be smoothed/transformed)
        - detector_params: JSON with sorted detector parameters
        - detection_metadata: JSON with missing_ratio, severity, direction, etc.
        - created_at: When detection was performed (UTC, millisecond precision)

    Primary Key: (metric_name, detector_id, timestamp)
    """
    return TableModel(
        columns=[
            ColumnDefinition("metric_name", "String"),
            ColumnDefinition("detector_id", "String"),
            ColumnDefinition("detector_name", "String"),
            ColumnDefinition("timestamp", "DateTime64(3, 'UTC')"),
            ColumnDefinition("is_anomaly", "Bool"),
            ColumnDefinition("confidence_lower", "Nullable(Float64)", nullable=True),
            ColumnDefinition("confidence_upper", "Nullable(Float64)", nullable=True),
            ColumnDefinition("value", "Nullable(Float64)", nullable=True),
            ColumnDefinition("processed_value", "Nullable(Float64)", nullable=True),
            ColumnDefinition("detector_params", "String"),
            ColumnDefinition("detection_metadata", "String"),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["metric_name", "detector_id", "timestamp"],
        engine="ReplacingMergeTree(created_at)",
        order_by=["metric_name", "detector_id", "timestamp"],
        version_column="created_at",
    )


def get_tasks_table_model() -> TableModel:
    """
    Get TableModel for _dtk_tasks table.

    Schema:
        - metric_name: Metric identifier
        - detector_id: Detector identifier (or "load" for loading tasks)
        - process_type: Type of process ("load" or "detect")
        - status: Task status ("running", "completed", "failed")
        - started_at: When task started (UTC, millisecond precision)
        - updated_at: Last update timestamp (UTC, millisecond precision)
        - last_processed_timestamp: Last successfully processed timestamp
        - error_message: Error message if failed (nullable)
        - timeout_seconds: Task timeout in seconds
        - last_alert_sent: Timestamp of last sent alert (nullable, for cooldown tracking)
        - alert_count: Number of alerts sent for this metric (for statistics)

    Primary Key: (metric_name, detector_id, process_type)

    This table serves multiple purposes:
    1. Locking: Only one process can run for a given (metric, detector, type)
    2. Resume: Stores last_processed_timestamp to resume from interruptions
    3. Alert cooldown: Tracks last_alert_sent timestamp to prevent alert spam
    """
    return TableModel(
        columns=[
            ColumnDefinition("metric_name", "String"),
            ColumnDefinition("detector_id", "String"),
            ColumnDefinition("process_type", "String"),
            ColumnDefinition("status", "String"),
            ColumnDefinition("started_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition(
                "last_processed_timestamp", "Nullable(DateTime64(3, 'UTC'))", nullable=True
            ),
            ColumnDefinition("error_message", "Nullable(String)", nullable=True),
            ColumnDefinition("timeout_seconds", "Int32"),
            ColumnDefinition("last_alert_sent", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
            ColumnDefinition("alert_count", "UInt32", default="0"),
            ColumnDefinition("last_recovery_sent", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
        ],
        primary_key=["metric_name", "detector_id", "process_type"],
        engine="MergeTree",
        order_by=["metric_name", "detector_id", "process_type"],
    )


def get_alert_states_table_model() -> TableModel:
    """
    Get TableModel for _dtk_alert_states table.

    Stores alert state independently per alerting config (not per metric).
    Each alerting config block in metric YAML gets its own row identified
    by a hash of the config parameters.

    Schema:
        - metric_name: Metric identifier
        - alert_config_id: MD5 hash of alerting config params (channels, conditions, etc.)
        - last_alert_sent: Timestamp of last sent alert (nullable)
        - last_recovery_sent: Timestamp of last sent recovery notification (nullable)
        - alert_count: Total alerts sent for this config
        - updated_at: Last update timestamp

    Primary Key: (metric_name, alert_config_id)
    Engine: ReplacingMergeTree(updated_at)
    """
    return TableModel(
        columns=[
            ColumnDefinition("metric_name", "String"),
            ColumnDefinition("alert_config_id", "String"),
            ColumnDefinition(
                "last_alert_sent",
                "Nullable(DateTime64(3, 'UTC'))",
                nullable=True,
            ),
            ColumnDefinition(
                "last_recovery_sent",
                "Nullable(DateTime64(3, 'UTC'))",
                nullable=True,
            ),
            ColumnDefinition("alert_count", "UInt32", default="0"),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["metric_name", "alert_config_id"],
        engine="ReplacingMergeTree(updated_at)",
        order_by=["metric_name", "alert_config_id"],
        version_column="updated_at",
    )


def get_metrics_table_model() -> TableModel:
    """
    Get TableModel for _dtk_metrics table.

    This table stores metric configuration metadata for analytics dashboards.
    It is INFORMATIONAL ONLY - does not affect library logic.
    Updated on every dtk run via DELETE + INSERT pattern.

    Schema:
        - metric_name: Metric identifier (PRIMARY KEY)
        - description: Optional metric description
        - path: Path to .yml config file
        - interval: Interval as string ("10min", "1h", etc.)
        - loading_start_time: Start time for initial data loading
        - loading_batch_size: Batch size for loading operations
        - is_alert_enabled: Whether alerting is enabled (0/1)
        - timezone: Timezone for alerts (e.g., "Europe/Moscow")
        - direction: Required anomaly direction ("same", "any", "up", "down")
        - consecutive_anomalies: Consecutive anomalies to trigger alert
        - no_data_alert: Whether to alert on missing data (0/1)
        - min_detectors: Minimum detectors that must agree
        - tags: JSON array of tags
        - enabled: Whether metric is enabled for processing (0/1)
        - created_at: First time config was saved (UTC, millisecond precision)
        - updated_at: Last config update (UTC, millisecond precision)

    Primary Key: (metric_name)
    Engine: MergeTree (uses DELETE + INSERT for guaranteed uniqueness)
    """
    return TableModel(
        columns=[
            ColumnDefinition("metric_name", "String"),
            ColumnDefinition("description", "Nullable(String)", nullable=True),
            ColumnDefinition("path", "String"),
            ColumnDefinition("interval", "String"),
            ColumnDefinition("loading_start_time", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
            ColumnDefinition("loading_batch_size", "UInt32"),
            ColumnDefinition("is_alert_enabled", "UInt8"),
            ColumnDefinition("timezone", "Nullable(String)", nullable=True),
            ColumnDefinition("direction", "Nullable(String)", nullable=True),
            ColumnDefinition("consecutive_anomalies", "UInt32"),
            ColumnDefinition("no_data_alert", "UInt8"),
            ColumnDefinition("min_detectors", "UInt32"),
            ColumnDefinition("tags", "String"),
            ColumnDefinition("enabled", "UInt8"),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["metric_name"],
        engine="MergeTree",
        order_by=["metric_name"],
    )


def get_autotune_runs_table_model() -> TableModel:
    """
    Get TableModel for _dtk_autotune_runs table.

    Records one row per ``dtk autotune`` run: the inputs (training period,
    labels, scoring metric, mode) and the outputs (chosen seasonality,
    detector type + params, CV score, decision log, candidate detector ids,
    the generated config) of the whole tuning pipeline. This is an audit
    trail — informational, never read by the load/detect/alert logic — so it
    is deliberately NOT pruned by ``dtk clean --orphaned-metrics``.

    Schema:
        - metric_name: Metric the run tuned
        - run_id: Deterministic short id (hash of the run inputs/outputs)
        - created_at: When the run completed (UTC, millisecond precision)
        - training_period_start/end: Training span bounds (nullable)
        - interval_seconds: Metric interval in seconds
        - labels_json: Canonical incident labels (JSON)
        - mode: "supervised" | "unsupervised"
        - scoring_metric: Optimization target (e.g. "mcc")
        - score: Cross-validated score of the winner (nullable)
        - chosen_seasonality_json: Chosen seasonality_components (JSON)
        - chosen_detector_type: Winning detector type (nullable on failure)
        - chosen_detector_params_json: Winning detector params (JSON)
        - winning_detector_id: Hash of the winning detector (nullable)
        - candidate_detector_ids_json: All evaluated detector ids (JSON)
        - decision_log_json: Ordered human-readable rationale entries (JSON)
        - generated_config_path: Path of the emitted tuned config (nullable)
        - generated_config_text: Full text of the emitted tuned config
        - status: "success" | "failed"
        - error_message: Error detail when failed (nullable)

    Primary Key: (metric_name, run_id)
    Engine: ReplacingMergeTree(created_at)
    """
    return TableModel(
        columns=[
            ColumnDefinition("metric_name", "String"),
            ColumnDefinition("run_id", "String"),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition(
                "training_period_start", "Nullable(DateTime64(3, 'UTC'))", nullable=True
            ),
            ColumnDefinition(
                "training_period_end", "Nullable(DateTime64(3, 'UTC'))", nullable=True
            ),
            ColumnDefinition("interval_seconds", "Int32"),
            ColumnDefinition("labels_json", "String"),
            ColumnDefinition("mode", "String"),
            ColumnDefinition("scoring_metric", "String"),
            ColumnDefinition("score", "Nullable(Float64)", nullable=True),
            ColumnDefinition("chosen_seasonality_json", "String"),
            ColumnDefinition("chosen_detector_type", "Nullable(String)", nullable=True),
            ColumnDefinition("chosen_detector_params_json", "String"),
            ColumnDefinition("winning_detector_id", "Nullable(String)", nullable=True),
            ColumnDefinition("candidate_detector_ids_json", "String"),
            ColumnDefinition("decision_log_json", "String"),
            ColumnDefinition("generated_config_path", "Nullable(String)", nullable=True),
            ColumnDefinition("generated_config_text", "String"),
            ColumnDefinition("status", "String"),
            ColumnDefinition("error_message", "Nullable(String)", nullable=True),
        ],
        primary_key=["metric_name", "run_id"],
        engine="ReplacingMergeTree(created_at)",
        order_by=["metric_name", "run_id"],
        version_column="created_at",
    )


def get_jobs_table_model() -> TableModel:
    """
    Get TableModel for _dtk_jobs table (hosted platform only).

    One row per job ``dtk serve`` spawned (a ``dtk run`` / ``unlock`` /
    ``clean`` subprocess, or an advisory autotune), rewritten as the job progresses, so job history
    survives a restart and any replica can answer ``get_job``. Created only by
    ``dtk serve`` with writes enabled — never by the pipeline's
    ``ensure_tables()``. Not metric-keyed, so ``dtk clean`` never touches it.

    Schema:
        - job_id: Random id returned by the action
        - kind: "run" | "unlock" | "clean" | …
        - label: Human-readable command summary
        - actor / via: Who started it, and through which door
        - status: "running" | "done" | "failed" | "stopped"
        - exit_code: Process exit code (nullable while running)
        - log_tail: The last lines of merged stdout/stderr
        - result_json: The job's structured result (an advisory autotune's
          winner), JSON; null for jobs that report none
        - started_at / finished_at: UTC, millisecond precision
        - updated_at: Version column (last writer wins)

    Primary Key: (job_id)
    Engine: ReplacingMergeTree(updated_at)
    """
    return TableModel(
        columns=[
            ColumnDefinition("job_id", "String"),
            ColumnDefinition("kind", "String"),
            ColumnDefinition("label", "String"),
            ColumnDefinition("actor", "Nullable(String)", nullable=True),
            ColumnDefinition("via", "String"),
            ColumnDefinition("status", "String"),
            ColumnDefinition("exit_code", "Nullable(Int32)", nullable=True),
            ColumnDefinition("log_tail", "String"),
            ColumnDefinition("result_json", "Nullable(String)", nullable=True),
            ColumnDefinition("started_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("finished_at", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["job_id"],
        engine="ReplacingMergeTree(updated_at)",
        order_by=["job_id"],
        version_column="updated_at",
    )


def get_audit_log_table_model() -> TableModel:
    """
    Get TableModel for _dtk_audit_log table (hosted platform only).

    One append-only row per action attempted through ``dtk serve`` — allowed,
    denied or failed — naming who, through which door, what, on which target,
    with which parameters. Created only by ``dtk serve`` with writes enabled;
    never read by the pipeline; never pruned by ``dtk clean``.

    Schema:
        - audit_id: Random id
        - created_at: UTC, millisecond precision
        - actor: The person's identity (nullable: anonymous)
        - via: "mcp" | "web" | "api"
        - action: e.g. "run_pipeline", "unlock"
        - target: Selector / metric / job id (nullable)
        - params_json: The action's arguments (JSON)
        - result: "ok" | "denied" | "error"
        - detail: The refusal or error message, or a short outcome (nullable)
        - job_id: The spawned job, when there is one (nullable)

    Primary Key: (audit_id)
    Engine: MergeTree
    """
    return TableModel(
        columns=[
            ColumnDefinition("audit_id", "String"),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("actor", "Nullable(String)", nullable=True),
            ColumnDefinition("via", "String"),
            ColumnDefinition("action", "String"),
            ColumnDefinition("target", "Nullable(String)", nullable=True),
            ColumnDefinition("params_json", "String"),
            ColumnDefinition("result", "String"),
            ColumnDefinition("detail", "Nullable(String)", nullable=True),
            ColumnDefinition("job_id", "Nullable(String)", nullable=True),
        ],
        primary_key=["audit_id"],
        engine="MergeTree",
        order_by=["created_at", "audit_id"],
    )


def get_metric_links_table_model() -> TableModel:
    """
    Get TableModel for _dtk_metric_links table (RFC 0002 phase 3a).

    One row per learned co-anomaly link A → B (B tends to be anomalous when A
    is), written by ``dtk correlate``, which replaces the whole set on each run.
    Created only by that command — never by the pipeline's ``ensure_tables()`` —
    and never read by load / detect / alert. ``dtk clean`` removes the rows of a
    purged metric on either side.

    Schema:
        - metric_name: A, the metric whose episodes were tested
        - linked_metric: B, the metric found anomalous with them
        - share: Fraction of A's episodes a B episode overlapped
        - lift: share / the circular-shift null's mean share
        - p_value: Fraction of shifted shares at least as large
        - episodes / co_episodes: A's episodes in the span / overlapped by B
        - lag_seconds: Median B onset minus A onset over the overlaps (nullable)
        - window_start / window_end: The span both metrics covered
        - created_at: When the link was learned (version column)

    Primary Key: (metric_name, linked_metric)
    Engine: ReplacingMergeTree(created_at)
    """
    return TableModel(
        columns=[
            ColumnDefinition("metric_name", "String"),
            ColumnDefinition("linked_metric", "String"),
            ColumnDefinition("share", "Float64"),
            ColumnDefinition("lift", "Float64"),
            ColumnDefinition("p_value", "Float64"),
            ColumnDefinition("episodes", "Int32"),
            ColumnDefinition("co_episodes", "Int32"),
            ColumnDefinition("lag_seconds", "Nullable(Float64)", nullable=True),
            ColumnDefinition("window_start", "DateTime64(3, 'UTC')"),
            ColumnDefinition("window_end", "DateTime64(3, 'UTC')"),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["metric_name", "linked_metric"],
        engine="ReplacingMergeTree(created_at)",
        order_by=["metric_name", "linked_metric"],
        version_column="created_at",
    )


def get_incident_state_table_model() -> TableModel:
    """
    Get TableModel for _dtk_incident_state table (RFC 0002 phase 4b).

    One row per alert incident: the grouped alerts of one lineage family on one
    channel, followed across ``dtk run`` invocations. Written by the alert-grouping
    flush only when ``correlation.alert_grouping`` is set; created by that path,
    never by the pipeline's ``ensure_tables()``. A row is rewritten as the incident
    changes (a newer ``updated_at`` supersedes the older version).

    Schema:
        - incident_id: Random hex id (the key)
        - family: The lineage family (measure)
        - channel: The alert channel name
        - lead_metric: The metric that led the incident's first message
        - status: open / resolved / expired
        - opened_at / last_activity_at / closed_at: UTC times (closed_at nullable)
        - members_json: {metric: {first_alert, last_alert, recovered_at,
          notify_on_recovery}}
        - updated_at: Version column

    Primary Key: incident_id
    Engine: ReplacingMergeTree(updated_at)
    """
    return TableModel(
        columns=[
            ColumnDefinition("incident_id", "String"),
            ColumnDefinition("family", "String"),
            ColumnDefinition("channel", "String"),
            ColumnDefinition("lead_metric", "String"),
            ColumnDefinition("status", "String"),
            ColumnDefinition("opened_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("last_activity_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("closed_at", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
            ColumnDefinition("members_json", "String"),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["incident_id"],
        engine="ReplacingMergeTree(updated_at)",
        order_by=["incident_id"],
        version_column="updated_at",
    )


# Table names as constants
TABLE_DATAPOINTS = "_dtk_datapoints"
TABLE_DETECTIONS = "_dtk_detections"
TABLE_TASKS = "_dtk_tasks"
TABLE_METRICS = "_dtk_metrics"
TABLE_ALERT_STATES = "_dtk_alert_states"
TABLE_AUTOTUNE_RUNS = "_dtk_autotune_runs"
TABLE_JOBS = "_dtk_jobs"
TABLE_AUDIT_LOG = "_dtk_audit_log"
TABLE_METRIC_LINKS = "_dtk_metric_links"
TABLE_INCIDENT_STATE = "_dtk_incident_state"

# Map of table names to model factories
INTERNAL_TABLES = {
    TABLE_DATAPOINTS: get_datapoints_table_model,
    TABLE_DETECTIONS: get_detections_table_model,
    TABLE_TASKS: get_tasks_table_model,
    TABLE_METRICS: get_metrics_table_model,
    TABLE_ALERT_STATES: get_alert_states_table_model,
    TABLE_AUTOTUNE_RUNS: get_autotune_runs_table_model,
}

# The hosted platform's own tables (`dtk serve` with writes enabled). Kept out of
# INTERNAL_TABLES on purpose: the pipeline's ensure_tables() never creates them, so
# a project that never runs the platform gets no new tables.
PLATFORM_TABLES = {
    TABLE_JOBS: get_jobs_table_model,
    TABLE_AUDIT_LOG: get_audit_log_table_model,
}

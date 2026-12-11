"""
Project configuration models.

Defines configuration structure for detectkit_project.yml.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def resolve_web_url(value: object) -> "str | None":
    """Resolve a raw ``web_url`` value: ``${VAR}`` read, empty or unset variable ⇒ ``None``.

    Otherwise it must be an http(s) URL; the trailing ``/`` is dropped. Shared by
    :class:`ProjectConfig` and the ``dtk test-alert`` preview (a raw dict).
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("web_url must be a URL string")
    from detectkit.utils.env_interpolation import interpolate_env_vars  # noqa: PLC0415

    url = str(interpolate_env_vars(value)).strip()
    if not url or "${" in url or "env_var(" in url:
        return None  # empty, or the variable isn't set here: no web deployed here
    if not url.startswith(("http://", "https://")):
        raise ValueError("web_url must be an http:// or https:// URL")
    return url.rstrip("/")


def metric_web_url(web_url: "str | None", project: str, metric: str) -> "str | None":
    """``<web_url>/ui/<project>?metric=<metric>``, or ``None`` without a ``web_url``."""
    if not web_url:
        return None
    from urllib.parse import quote  # noqa: PLC0415

    return f"{web_url}/ui/{quote(project, safe='')}?metric={quote(metric, safe='')}"


def resolve_alert_help_url(value: "str | bool | None") -> "str | None":
    """Resolve a raw ``alert_help_url`` config value to a concrete URL or None.

    Shared by :meth:`ProjectConfig.resolve_alert_help_url` and the ``dtk
    test-alert`` preview (which reads the project YAML as a raw dict), so the
    tri-state rule lives in one place:

    - ``False`` → ``None`` (the link is hidden).
    - a non-empty string → that URL (a custom runbook/wiki page).
    - ``None`` / ``True`` / empty → the official detectkit guide.
    """
    from detectkit.alerting.channels.branding import BRAND_ALERT_GUIDE_URL

    if value is False:
        return None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return BRAND_ALERT_GUIDE_URL


class ProjectPathsConfig(BaseModel):
    """
    Project directory paths configuration.

    Attributes:
        metrics: Directory containing metric YAML files
        sql: Directory containing SQL query files
        templates: Directory containing alert templates
    """

    metrics: str = Field(default="metrics", description="Metrics directory")
    sql: str = Field(default="sql", description="SQL files directory")
    templates: str = Field(default="templates", description="Templates directory")


class ProjectTablesConfig(BaseModel):
    """
    Default internal table names for the project.

    Attributes:
        datapoints: Default datapoints table name
        detections: Default detections table name
        tasks: Default tasks table name
        metrics: Default metrics configuration table name
    """

    datapoints: str = Field(default="_dtk_datapoints", description="Default datapoints table")
    detections: str = Field(default="_dtk_detections", description="Default detections table")
    tasks: str = Field(default="_dtk_tasks", description="Default tasks table")
    metrics: str = Field(default="_dtk_metrics", description="Default metrics config table")


class ProjectTimeoutsConfig(BaseModel):
    """
    Default timeout values for operations (in seconds).

    Attributes:
        load: Timeout for data loading operations
        detect: Timeout for detection operations
        alert: Timeout for alerting operations
    """

    load: int = Field(default=3600, description="Load timeout (seconds)")
    detect: int = Field(default=7200, description="Detect timeout (seconds)")
    alert: int = Field(default=300, description="Alert timeout (seconds)")

    @field_validator("load", "detect", "alert")
    @classmethod
    def validate_timeout(cls, v: int) -> int:
        """Validate timeout value."""
        if v < 1:
            raise ValueError("Timeout must be at least 1 second")
        if v > 86400:  # 24 hours
            raise ValueError("Timeout cannot exceed 24 hours (86400 seconds)")
        return v


class ProjectErrorAlertingConfig(BaseModel):
    """
    Project-level error alerting configuration.

    Sent when ``TaskManager.run_metric`` raises any exception (including
    DB connection errors that affect every metric in the run). Channels
    are looked up by name in the channel profile, just like per-metric
    alerts.

    Behaviour:
    - At most one alert per ``dtk run`` invocation. Subsequent metric
      failures in the same run are suppressed (an in-memory flag), and
      the run aborts after the first error alert is dispatched — there's
      no point loading the rest if e.g. the DB is unreachable.
    - No persistent cooldown between separate ``dtk run`` invocations.
      Persisting state in the DB would not help when the DB itself is
      down, and a local file would break the dbt-style stateless model.

    Attributes:
        enabled: Master switch for project error alerting.
        channels: Channel names from the channel profile to dispatch to.
        template: Custom message body. Supports ``{metric_name}``,
            ``{error_type}``, ``{error_message}``, ``{description}``,
            ``{description_line}``, ``{mentions}``, ``{mentions_line}``,
            ``{status}``, ``{timestamp}``, ``{timezone}``.
        mentions: Users/groups to mention in the alert.
        timezone: Optional display timezone for ``{timestamp}``.
    """

    enabled: bool = Field(default=False, description="Enable project error alerting")
    channels: list[str] = Field(
        default_factory=list, description="Channel names to dispatch error alerts to"
    )
    template: str | None = Field(default=None, description="Custom error message template")
    mentions: list[str] = Field(
        default_factory=list, description="Users/groups to mention in error alerts"
    )
    timezone: str | None = Field(
        default=None, description="Optional display timezone for {timestamp}"
    )


class AlertGroupingConfig(BaseModel):
    """Opt-in alert grouping by declared lineage (RFC 0002 phase 4).

    With it set, the alerts of one lineage family that fire in the same ``dtk run``
    reach each channel as **one** message, led by the family total, with the other
    members in an "Also alerting" section. The alert decision, cooldown, recovery and
    every id stay per metric; only dispatch changes. A metric opts out with its own
    ``alert_grouping: false``.

    ``window`` and ``max_open`` drive the incident state across runs (phase 4b): how
    long a resolved incident stays joinable, and how long an incident with no member
    activity stays open. Phase 4a validates and keeps them.
    """

    window: str | int = Field(
        default="30min",
        description="How long a resolved incident stays joinable (duration or seconds)",
    )
    max_open: str | int = Field(
        default="24h",
        description="An incident with no member activity this long closes (duration or seconds)",
    )

    @field_validator("window", "max_open")
    @classmethod
    def validate_duration(cls, v: str | int) -> str | int:
        """A positive duration (``"30min"``, ``"24h"``) or a number of seconds."""
        from detectkit.core.interval import Interval

        try:
            seconds = Interval(v).seconds
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"alert_grouping durations must be like '30min' or '24h': {exc}"
            ) from exc
        if seconds <= 0:
            raise ValueError("alert_grouping durations must be positive")
        return v


class ProjectCorrelationConfig(BaseModel):
    """How metrics are grouped for cross-metric reads (RFC 0002).

    ``scope_tags`` splits the project into **scopes**: a metric belongs to the
    scope of each listed tag it carries, and a metric carrying none of them
    belongs to one shared "rest" scope. Same-source relations (and the "also
    anomalous" neighbours of an anomaly event) are found only between metrics
    that share a scope, and a shared-dimension table is judged per scope.
    Declared ``lineage`` crosses scopes: it is a statement, not an inference.
    Unset or empty, the whole project is one scope (the default).

    ``learned_links`` lets the links ``dtk correlate`` learned join anomaly events as
    ``co_anomaly`` edges (RFC 0002 phase 3a). Off by default: the links are shown by
    ``get_related_metrics`` but never group anything.

    ``independent`` lists metric pairs someone checked and confirmed unrelated, so
    the "looks derived" lint (``dtk lineage check``, RFC 0002 phase 3b) stops
    flagging them. Each entry is two metric names.
    """

    scope_tags: list[str] = Field(
        default_factory=list,
        description=(
            "Metric tags that split the project into correlation scopes. Unset: "
            "the whole project is one scope."
        ),
    )

    learned_links: bool = Field(
        default=False,
        description=(
            "Let links learned by `dtk correlate` join anomaly events as "
            "`co_anomaly` edges. Off: they are shown, never used to group."
        ),
    )

    alert_grouping: AlertGroupingConfig | None = Field(
        default=None,
        description=(
            "Opt-in: alerts of one lineage family firing in the same run reach each "
            "channel as one message led by the total. Unset: every alert goes out alone."
        ),
    )

    independent: list[list[str]] = Field(
        default_factory=list,
        description=(
            "Metric pairs confirmed unrelated: the 'looks derived' lint "
            "(`dtk lineage check`) no longer flags them. Each entry is two names."
        ),
    )

    @field_validator("independent")
    @classmethod
    def validate_independent(cls, v: list[list[str]]) -> list[list[str]]:
        """Each entry is two different non-empty metric names; duplicates dropped."""
        out: list[list[str]] = []
        for entry in v:
            names = [n.strip() if isinstance(n, str) else n for n in entry]
            if (
                len(names) != 2
                or not all(isinstance(n, str) and n for n in names)
                or names[0] == names[1]
            ):
                raise ValueError(
                    "correlation.independent entries must be two different metric names, "
                    f"got {entry!r}"
                )
            pair = sorted(names)
            if pair not in out:
                out.append(pair)
        return out

    def independent_pairs(self) -> set[frozenset[str]]:
        """The confirmed-unrelated pairs, as unordered pairs."""
        return {frozenset(entry) for entry in self.independent}

    @field_validator("scope_tags")
    @classmethod
    def validate_scope_tags(cls, v: list[str]) -> list[str]:
        """Tags are non-empty strings; order is kept, duplicates dropped."""
        out: list[str] = []
        for tag in v:
            tag = tag.strip() if isinstance(tag, str) else tag
            if not isinstance(tag, str) or not tag:
                raise ValueError("correlation.scope_tags entries must be non-empty tag names")
            if tag not in out:
                out.append(tag)
        return out

    def scopes_of(self, tags: "list[str] | None") -> frozenset[str]:
        """The scopes a metric with *tags* belongs to (``""`` = the rest scope)."""
        if not self.scope_tags:
            return frozenset({""})
        mine = frozenset(t for t in self.scope_tags if t in (tags or []))
        return mine or frozenset({""})


class ProjectConfig(BaseModel):
    """
    Project configuration loaded from detectkit_project.yml.

    Attributes:
        name: Project name
        version: Project version
        paths: Directory paths configuration
        tables: Default table names
        timeouts: Operation timeouts
        default_profile: Default database profile to use
        source_profile: Default hybrid-mode source profile (see
            MetricConfig.source_profile)

    Example YAML:
        ```yaml
        name: "my_analytics_project"
        version: "1.0"

        paths:
          metrics: "metrics"
          sql: "sql"
          templates: "templates"

        tables:
          datapoints: "_dtk_datapoints"
          detections: "_dtk_detections"
          tasks: "_dtk_tasks"
          metrics: "_dtk_metrics"

        timeouts:
          load: 3600
          detect: 7200
          alert: 300

        default_profile: "clickhouse_prod"
        ```
    """

    name: str = Field(..., description="Project name")
    version: str = Field(default="1.0", description="Project version")
    paths: ProjectPathsConfig = Field(
        default_factory=ProjectPathsConfig, description="Directory paths"
    )
    tables: ProjectTablesConfig = Field(
        default_factory=ProjectTablesConfig, description="Default table names"
    )
    timeouts: ProjectTimeoutsConfig = Field(
        default_factory=ProjectTimeoutsConfig, description="Operation timeouts"
    )
    default_profile: str = Field(..., description="Default database profile")
    error_alerting: ProjectErrorAlertingConfig | None = Field(
        default=None,
        description="Project-level error alerting (DB outages, query failures, etc.)",
    )
    # "How to read this alert" link surfaced on every default-rendered alert so
    # stakeholders (PMs, analysts, on-call) can click through to a plain-language
    # explanation of what they're seeing. Tri-state:
    #   - unset / None  → the official detectkit guide (brand default)
    #   - a URL string  → your own runbook/wiki page instead
    #   - false         → hide the link entirely
    # Resolved via ``resolve_alert_help_url()`` and stamped onto ``AlertData``.
    alert_help_url: str | bool | None = Field(
        default=None,
        description=(
            "Link to a guide explaining how to read an alert, shown on every "
            "alert. Defaults to the official docs; set a URL for your own page, "
            "or false to hide it."
        ),
    )
    # Where this project's web app lives (`dtk serve`'s `/ui`, the part before `/ui`).
    # Set ⇒ every alert links to the metric there ("Open in detectkit"); unset ⇒ no
    # link and messages unchanged, so a project whose web isn't deployed never sends
    # a dead link. `${VAR}` reads the environment, so one config serves every place
    # it runs (the variable unset or empty ⇒ no link).
    web_url: str | None = Field(
        default=None,
        description=(
            "Base URL of this project's dtk serve web app (the part before /ui). "
            "When set, every alert links to its metric there. Supports ${VAR}."
        ),
    )
    # Project-wide default false-alert-rate (FDR) budget for manual tuning. The
    # `dtk tune` cockpit flags — non-intrusively — when the share of fired alerts
    # that don't overlap a real incident exceeds this fraction, so you have a
    # target to tune against. A per-metric `false_alert_budget` overrides it.
    # Labeling stays optional: the budget only colours an already-computed number,
    # it never blocks anything or affects the load/detect/alert pipeline.
    false_alert_budget: float | None = Field(
        default=None,
        description=(
            "Default false-alert-rate budget (a fraction in (0, 1], e.g. 0.3 = "
            "30%) the `dtk tune` cockpit flags when exceeded. Per-metric "
            "`false_alert_budget` takes priority; unset → a built-in default."
        ),
    )
    # Metric lineage policy (RFC 0002). ``required`` makes a metric without a
    # ``lineage`` block fail to load — the guarantee for generated metrics, whose
    # generator knows the measure and the slice it built the SQL from.
    lineage: Literal["optional", "required"] = Field(
        default="optional",
        description=(
            "`required`: every metric must declare `lineage` (what it counts), or the "
            "project fails to load. Default `optional`."
        ),
    )
    # Correlation scopes for the cross-metric reads (RFC 0002): anomaly events and
    # get_related_metrics. Read-only metadata — the pipeline never consults it.
    correlation: ProjectCorrelationConfig = Field(
        default_factory=ProjectCorrelationConfig,
        description="Cross-metric correlation settings (scope_tags).",
    )
    # Project-wide default data-maturity delay. Useful when every metric reads
    # from the same upstream pipeline (e.g. one dbt project that finishes a few
    # minutes after each interval closes). A per-metric ``loading_delay``
    # overrides it; ``loading_delay: 0`` on a metric opts that metric out.
    # Only sensible project-wide when the metrics genuinely share the upstream
    # schedule — otherwise set it per metric.
    loading_delay: str | int | None = Field(
        default=None,
        description=(
            "Default data-maturity delay before the newest interval is trusted "
            "as complete (duration string like '10min' or seconds). Per-metric "
            "loading_delay overrides it; 0 on a metric opts out."
        ),
    )
    # Project-wide default source profile for hybrid mode (see
    # MetricConfig.source_profile). Useful when most metrics read from the
    # same source database that differs from where _dtk_* state lives. A
    # per-metric source_profile overrides it; unset on both means every
    # metric's SQL runs through the active state profile (today's behavior).
    source_profile: str | None = Field(
        default=None,
        description=(
            "Default profiles.yml profile whose database runs metric SQL "
            "(hybrid mode); _dtk_* state stays in the active (state) "
            "profile. Per-metric source_profile overrides it."
        ),
    )

    @field_validator("loading_delay")
    @classmethod
    def validate_loading_delay(cls, v: "str | int | None") -> "str | int | None":
        """A delay, if set, must parse as a duration (any zero form = no delay)."""
        # Shared with MetricConfig.loading_delay so the accepted grammar and
        # error message can't drift between the two levels. Imported lazily to
        # keep this module import-light (no cycle exists either way).
        from detectkit.config.metric_config import validate_loading_delay_value

        return validate_loading_delay_value(v)

    @field_validator("false_alert_budget")
    @classmethod
    def validate_false_alert_budget(cls, v: float | None) -> float | None:
        """A budget, if set, is a false-alert-rate fraction in ``(0, 1]``."""
        if v is None:
            return v
        if not 0.0 < v <= 1.0:
            raise ValueError("false_alert_budget must be a fraction in (0, 1] (e.g. 0.3 = 30%)")
        return v

    @field_validator("web_url", mode="before")
    @classmethod
    def validate_web_url(cls, v: object) -> str | None:
        """See :func:`resolve_web_url`."""
        return resolve_web_url(v)

    def metric_web_url(self, metric: str) -> str | None:
        """The link to *metric* in this project's web app, or ``None`` without ``web_url``."""
        return metric_web_url(self.web_url, self.name, metric)

    @field_validator("alert_help_url")
    @classmethod
    def validate_alert_help_url(cls, v: "str | bool | None") -> "str | bool | None":
        """A string override must look like an http(s) URL; ``True`` means default."""
        if isinstance(v, str):
            v = v.strip()
            if not v:
                return None  # empty string behaves like "use the default"
            if not (v.startswith("http://") or v.startswith("https://")):
                raise ValueError(
                    "alert_help_url must be an http(s) URL, false (to hide), "
                    "or unset (to use the default)"
                )
        return v

    def resolve_alert_help_url(self) -> str | None:
        """Resolve the configured ``alert_help_url`` to a concrete URL or None.

        Defaults to the official detectkit guide; a string redirects to your own
        page; ``false`` hides the link. See :func:`resolve_alert_help_url`.
        """
        return resolve_alert_help_url(self.alert_help_url)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        """Validate project name."""
        if not v:
            raise ValueError("Project name cannot be empty")
        # Allow alphanumeric, underscore, dash, space
        if not all(c.isalnum() or c in ("_", "-", " ") for c in v):
            raise ValueError(
                "Project name can only contain alphanumeric characters, "
                "underscores, dashes, and spaces"
            )
        return v

    @classmethod
    def from_yaml_file(cls, path: Path) -> "ProjectConfig":
        """
        Load project configuration from YAML file.

        Args:
            path: Path to detectkit_project.yml

        Returns:
            ProjectConfig instance

        Raises:
            FileNotFoundError: If file doesn't exist
            ValueError: If YAML is invalid

        Example:
            >>> config = ProjectConfig.from_yaml_file(Path("detectkit_project.yml"))
        """
        import yaml

        if not path.exists():
            raise FileNotFoundError(f"Project config file not found: {path}")

        with open(path) as f:
            data = yaml.safe_load(f)

        if not data:
            raise ValueError(f"Empty project config file: {path}")

        return cls.model_validate(data)

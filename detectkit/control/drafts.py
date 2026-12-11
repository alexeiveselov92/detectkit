"""Project-free helpers behind the metric editor: validate a draft, read OSI.

These touch neither the database nor the filesystem — they turn text a person
is editing into a validated, JSON-safe view of it. ``dtk ui``'s Builder⇄YAML
tab sync, its live-validation chip and its "From OSI" sub-tab call them; the
hosted platform's editor will call the same functions.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from detectkit.control.errors import InvalidRequestError
from detectkit.control.metric_files import parse_metric_mapping


def require_text(value: Any, what: str = "the metric YAML") -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequestError(f"'text' must be a non-empty string ({what})")
    return value


def opt_str(payload: dict[str, Any], key: str) -> str | None:
    """An optional string field from a request body: ``None`` when absent, else validated."""
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidRequestError(f"'{key}' must be a string")
    return value


def json_safe_mapping(value: Any) -> Any:
    """Recursively coerce a parsed-YAML mapping into something ``json.dumps`` accepts.

    ``yaml.safe_load`` turns an *unquoted* date/datetime scalar (a bare
    ``2024-01-01`` or ``loading_start_time: 2024-01-01 00:00:00``) into a real
    ``date``/``datetime`` object — a value the raw-YAML textarea round-trips
    fine as text, but one the stdlib JSON encoder rejects outright. Every such
    value found anywhere in the mapping (nested in lists/dicts), and every
    non-string mapping key (YAML also allows bare bools/ints as keys), is
    coerced here so the mapping handed to the Builder form is always valid
    JSON — this never touches the on-disk text or the ``MetricConfig``
    validation, only the JSON view of it.
    """
    if isinstance(value, dict):
        # str(k) can collide (`{1: a, "1": b}`) — JSON keys must be strings, so
        # the later entry wins; a config exercising that is pathological enough
        # that the YAML tab (which keeps the raw text) is the right editor for it.
        return {str(k): json_safe_mapping(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        # YAML !!set / sequence variants: JSON has only arrays. Sets are sorted
        # by their string form so the seed is deterministic.
        items = sorted(value, key=str) if isinstance(value, set | frozenset) else list(value)
        return [json_safe_mapping(v) for v in items]
    if isinstance(value, datetime | date):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, bytes):
        # YAML !!binary: pydantic may coerce it to str at the config level, but the
        # raw mapping still holds bytes, which json.dumps rejects outright.
        return value.decode("utf-8", errors="replace")
    return value


def parse_metric_draft(text: Any) -> dict[str, Any]:
    """Validate draft metric YAML; return its name and parsed mapping.

    The same validation the create/update actions run (full ``MetricConfig`` plus
    a deep detector-params check), without writing anything. A failure raises —
    for an editor it means "stay on this tab, show the error".
    """
    config, data = parse_metric_mapping(require_text(text))
    return {"name": config.name, "data": json_safe_mapping(data)}


def parse_metric_source(text: str) -> tuple[dict[str, Any] | None, str | None]:
    """The Builder-seed mapping for a metric file's raw text, plus any parse error.

    A metric normally validates; a file hand-edited on disk into a broken state
    degrades to ``(None, <message>)`` instead of raising, so the raw text can
    still be served (the YAML tab works) with the Builder tab disabled.
    """
    try:
        _config, data = parse_metric_mapping(text)
    except Exception as exc:  # noqa: BLE001 — surfaced as parse_error, never raised
        return None, str(exc)
    return json_safe_mapping(data), None


def osi_inspect(text: Any) -> dict[str, Any]:
    """Summarize a pasted OSI semantic model: its models' metric and dataset names.

    Uses the real ``detectkit.semantic.parse_osi_models`` — the parser
    ``dtk osi import`` reads a file through — so a picker reflects exactly what
    an import would see. The ``detectkit.semantic`` import is local: OSI interop
    is an isolated layer the core never imports, and a session that never opens
    the OSI tab never pays for loading it.
    """
    from detectkit.semantic import parse_osi_models

    if not isinstance(text, str) or not text.strip():
        raise InvalidRequestError("'text' must be a non-empty string (the OSI model YAML)")
    models = parse_osi_models(text, source="<pasted OSI model>")
    return {
        "models": [
            {
                "name": m.name,
                "metrics": [mt.name for mt in m.metrics],
                "datasets": [d.name for d in m.datasets],
            }
            for m in models
        ]
    }


def osi_import(payload: dict[str, Any]) -> dict[str, Any]:
    """Compile one OSI metric into a native metric scaffold.

    Delegates to ``detectkit.semantic.importer.import_osi_metric`` — the exact
    function ``dtk osi import`` calls — so the editor and the CLI produce
    byte-identical output; only the model parsing happens over pasted text
    instead of a file. ``OsiError`` (including the "install detectkit[osi]"
    message when sqlglot is missing) propagates unchanged. Local import for the
    same isolation reason as :func:`osi_inspect`.
    """
    from detectkit.semantic import parse_osi_models
    from detectkit.semantic.importer import import_osi_metric

    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise InvalidRequestError("'text' must be a non-empty string (the OSI model YAML)")
    metric = payload.get("metric")
    if not isinstance(metric, str) or not metric.strip():
        raise InvalidRequestError("'metric' must be a non-empty string")
    interval = payload.get("interval")
    if isinstance(interval, str):
        if not interval.strip():
            raise InvalidRequestError("'interval' must be a non-empty string or int")
    elif not isinstance(interval, int):
        raise InvalidRequestError("'interval' must be a non-empty string or int")
    target = payload.get("target", "clickhouse")
    if target not in ("clickhouse", "cube"):
        raise InvalidRequestError("'target' must be 'clickhouse' or 'cube'")
    seasonality = payload.get("seasonality")
    if seasonality is not None and (
        not isinstance(seasonality, list) or not all(isinstance(s, str) for s in seasonality)
    ):
        raise InvalidRequestError("'seasonality' must be a list of strings")

    slice_ = payload.get("slice")
    if slice_ is not None and (
        not isinstance(slice_, dict)
        or not all(isinstance(k, str) and isinstance(v, str) for k, v in slice_.items())
    ):
        raise InvalidRequestError("'slice' must be a mapping of dimension: value strings")

    models = parse_osi_models(text, source="<pasted OSI model>")
    result = import_osi_metric(
        models=models,
        metric_name=metric,
        interval=interval,
        target=target,
        dataset=opt_str(payload, "dataset"),
        time_field=opt_str(payload, "time_field"),
        where=opt_str(payload, "where"),
        cube=opt_str(payload, "cube"),
        cube_measure=opt_str(payload, "cube_measure"),
        time_dimension=opt_str(payload, "time_dimension"),
        seasonality=seasonality,
        detector_type=opt_str(payload, "detector") or "mad",
        slice=slice_ or None,
    )
    return {
        "name": result.metric_name,
        "body": result.metric,
        "sql": result.sql,
        "fingerprint": result.fingerprint,
        "target": result.target,
        "warnings": result.warnings,
    }


def build_form_meta(profiles_config: Any) -> dict[str, Any]:
    """The Builder form's non-secret seed data: channel names/types + profile names.

    Deliberately drops each alert channel's *config* — webhook URLs, bot
    tokens, SMTP credentials, and everything else under ``alert_channels.<name>``
    besides ``type`` are secrets that must never reach the browser; only the
    channel's ``name`` (for the multi-select) and ``type`` (shown as a muted
    suffix) are safe to ship. Channels and profiles are name-sorted so the
    payload — and the rendered ``<select>``s — don't depend on YAML key order.
    """
    channels = [
        {"name": name, "type": str(cfg.get("type", ""))}
        for name, cfg in sorted(profiles_config.alert_channels.items())
    ]
    return {
        "channels": channels,
        "profiles": sorted(profiles_config.profiles),
        "default_profile": profiles_config.default_profile,
    }

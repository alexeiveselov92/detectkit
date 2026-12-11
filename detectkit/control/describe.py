"""How a metric is watched, in plain sentences (RFC 0004).

The Overview's "Watched by" column, its expanded row and the metric page header
all read this one describer, so the words never drift from the config. Each line
is a sentence for anyone plus the config keys under it, for people who know them:

- **Expected value** — what each statistical detector expects, from its window,
  seasonality and threshold;
- **Hard limits** — any ``manual_bounds``;
- **Alerts when** — the first enabled alerting block's rule;
- **Data and delivery** — interval, delay, channels and cooldown.

Pure: config in, JSON-safe mapping out. No database, no I/O.
"""

from __future__ import annotations

from typing import Any

_WINDOWED = {"mad": "median", "zscore": "mean", "iqr": "median"}
_SPREAD = {
    "mad": "typical deviations",
    "zscore": "standard deviations",
    "iqr": "interquartile ranges",
}
_THRESHOLD_DEFAULT = {"mad": 3.0, "zscore": 3.0, "iqr": 1.5, "autoreg": 3.0}
_WINDOW_DEFAULT = {"mad": 100, "zscore": 100, "iqr": 100, "autoreg": 200}
_SEASON_WORDS = {
    "hour": "hour of day",
    "hour_of_day": "hour of day",
    "dow": "day of week",
    "day_of_week": "day of week",
    "weekday": "day of week",
    "dom": "day of month",
    "day_of_month": "day of month",
    "month": "month",
    "minute": "minute",
}


def _num(value: float) -> str:
    """``3`` for 3.0, ``3.5`` for 3.5: a threshold as people say it."""
    return f"{value:g}"


def duration_words(seconds: float) -> str:
    """``30 days`` / ``6 hours`` / ``15 min``: a span rounded to its largest unit."""
    s = float(seconds)
    for size, one, many in (
        (7 * 86400, "week", "weeks"),
        (86400, "day", "days"),
        (3600, "hour", "hours"),
        (60, "min", "min"),
    ):
        if s >= size and (s % size == 0 or s >= 2 * size):
            n = round(s / size)
            # a whole number of weeks only; otherwise say it in days
            if size == 7 * 86400 and s % size:
                continue
            return f"{n} {one if n == 1 else many}"
    return f"{int(s)} s"


def _short_interval(seconds: int) -> str:
    for size, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _season_words(components: Any) -> str | None:
    if not components:
        return None
    parts: list[str] = []
    for comp in components:
        group = comp if isinstance(comp, list) else [comp]
        parts.append(" and ".join(_SEASON_WORDS.get(str(c), str(c)) for c in group))
    return ", ".join(parts)


def _expected_line(det: Any, interval_seconds: int) -> dict[str, str] | None:
    kind = det.type
    p = det.params or {}
    if kind in _WINDOWED:
        window = int(p.get("window_size", _WINDOW_DEFAULT[kind]))
        threshold = float(p.get("threshold", _THRESHOLD_DEFAULT[kind]))
        season = _season_words(p.get("seasonality_components"))
        span = duration_words(window * interval_seconds)
        where = f"the same {season}" if season else "every point"
        mode = p.get("seasonality_mode")
        text = (
            f"The {_WINDOWED[kind]} of {where} over the last {span}, "
            f"± {_num(threshold)} {_SPREAD[kind]}."
        )
        if mode == "baseline":
            text = (
                f"A level over the last {span} plus a {season or 'seasonal'} profile, "
                f"± {_num(threshold)} {_SPREAD[kind]} of what is left."
            )
        cfg = f"{kind} · window {window} ({span}) · threshold {_num(threshold)}"
        if season:
            cfg += f" · seasonality {season}"
        if p.get("transform"):
            cfg += f" · transform {p['transform']}"
        if p.get("detrend"):
            cfg += f" · detrend {p['detrend']}"
        return {"key": "Expected value", "text": text, "cfg": cfg}
    if kind == "autoreg":
        lags = int(p.get("lags", 5))
        window = int(p.get("window_size", _WINDOW_DEFAULT[kind]))
        threshold = float(p.get("threshold", _THRESHOLD_DEFAULT[kind]))
        span = duration_words(window * interval_seconds)
        return {
            "key": "Expected value",
            "text": (
                f"A forecast from the previous {lags} points, fitted on the last {span}, "
                f"± {_num(threshold)} typical errors."
            ),
            "cfg": f"autoreg · lags {lags} · window {window} ({span}) · threshold {_num(threshold)}",
        }
    if kind == "manual_bounds":
        return None
    return {
        "key": "Expected value",
        "text": f"The {kind} detector's own model.",
        "cfg": kind,
    }


def _limits_line(dets: list[Any]) -> dict[str, str] | None:
    bounds = [d for d in dets if d.type == "manual_bounds"]
    if not bounds:
        return None
    p = bounds[0].params or {}
    lo, hi = p.get("lower_bound"), p.get("upper_bound")
    if lo is not None and hi is not None:
        text = f"Never below {_num(float(lo))} or above {_num(float(hi))}."
    elif lo is not None:
        text = f"Never below {_num(float(lo))}."
    elif hi is not None:
        text = f"Never above {_num(float(hi))}."
    else:
        text = "Bounds are configured without a limit."
    cfg = "manual_bounds" + "".join(
        f" · {k} {_num(float(v))}" for k, v in (("lower", lo), ("upper", hi)) if v is not None
    )
    return {"key": "Hard limits", "text": text, "cfg": cfg}


def _alert_line(block: Any, n_detectors: int) -> dict[str, str]:
    parts: list[str] = []
    need = block.min_detectors
    if n_detectors > 1:
        parts.append(
            "all detectors agree"
            if need >= n_detectors
            else ("any detector flags it" if need <= 1 else f"{need} detectors agree")
        )
    k = block.consecutive_anomalies
    if block.anomaly_window and block.min_anomaly_share:
        parts.append(
            f"{round(block.min_anomaly_share * 100)}% of the last {block.anomaly_window} "
            "is out of range"
        )
    else:
        parts.append("for 1 point" if k <= 1 else f"for {k} points in a row")
    way = {"up": "only on rises", "down": "only on drops"}.get(block.direction)
    if way:
        parts.append(way)
    text = ", ".join(parts)
    text = text[0].upper() + text[1:] + "."
    cfg = f"consecutive {k} · {block.direction}"
    if n_detectors > 1:
        cfg = f"min_detectors {need} · " + cfg
    if block.anomaly_window and block.min_anomaly_share:
        cfg += f" · window {block.anomaly_window} share {_num(block.min_anomaly_share)}"
    return {"key": "Alerts when", "text": text, "cfg": cfg}


def _delivery_line(config: Any, block: Any | None, delay_seconds: int) -> dict[str, str]:
    interval = config.get_interval().seconds
    every = duration_words(interval)
    text = f"Every {every}"
    cfg = f"interval {_short_interval(interval)}"
    if delay_seconds:
        text += f", read {duration_words(delay_seconds)} late"
        cfg += f" · delay {_short_interval(delay_seconds)}"
    text += "."
    if block is not None and block.channels:
        text += f" Sent to {', '.join(block.channels)}"
        if block.alert_cooldown:
            text += f"; repeats after {block.alert_cooldown} at most"
            cfg += f" · cooldown {block.alert_cooldown}"
        text += "."
    elif block is None:
        text += " No alerts are sent."
    return {"key": "Data and delivery", "text": text, "cfg": cfg}


def _short(config: Any) -> str:
    dets = list(config.detectors or [])
    if not dets:
        return "no detectors"
    names = []
    for d in dets:
        label = "bounds" if d.type == "manual_bounds" else d.type
        if label not in names:
            names.append(label)
    head = " + ".join(names)
    windowed = next((d for d in dets if d.type in _WINDOWED or d.type == "autoreg"), None)
    if windowed is not None:
        season = _season_words((windowed.params or {}).get("seasonality_components"))
        if season:
            return f"{head} · by {season}"
        if (windowed.params or {}).get("detrend"):
            return f"{head} · trend"
    return head


def describe_metric(config: Any, delay_seconds: int = 0) -> dict[str, Any]:
    """``{short, lines}``: the "Watched by" label and the sentences behind it."""
    dets = list(config.detectors or [])
    interval = config.get_interval().seconds
    lines: list[dict[str, str]] = []
    seen: set[str] = set()
    for det in dets:
        line = _expected_line(det, interval)
        if line is not None and line["cfg"] not in seen:
            seen.add(line["cfg"])
            lines.append(line)
    limits = _limits_line(dets)
    if limits is not None:
        lines.append(limits)
    block = next((a for a in (config.alerting or []) if a.enabled), None)
    if block is not None:
        lines.append(_alert_line(block, len(dets)))
    lines.append(_delivery_line(config, block, delay_seconds))
    return {"short": _short(config), "lines": lines}

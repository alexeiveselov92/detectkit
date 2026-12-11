"""`engine: auto`, the default since RFC 0003 phase 4.

Without labels it runs the label-free profile engine; with labeled incidents, or a
`detector_types` restriction only the search honors, it runs the search. An explicit
engine is untouched. The choice and its reason lead the decision log and the header.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from detectkit.autotune import compute_run_id, emit_tuned_config, resolve_engine
from detectkit.autotune.labels import IncidentLabels, parse_incident_labels
from detectkit.autotune.runner import autotune_from_data
from detectkit.autotune.settings import TuneSettings
from detectkit.config.metric_config import AutoTuneConfig, MetricConfig


def _data(n: int = 24 * 7 * 6) -> dict:
    rng = np.random.default_rng(3)
    start = datetime(2026, 1, 5)
    ts = np.array([start + timedelta(hours=i) for i in range(n)], dtype="datetime64[ms]")
    hour = np.arange(n) % 24
    values = 100 + 30 * np.sin(2 * np.pi * hour / 24) + rng.normal(0, 3, n)
    values[n - 30 : n - 26] = 10  # one clear drop
    seas = np.array([f'{{"hour": {h}}}' for h in hour], dtype=object)
    return {
        "timestamp": ts,
        "value": values,
        "seasonality_data": seas,
        "seasonality_columns": ["hour"],
    }


def _labels(data: dict) -> IncidentLabels:
    ts = data["timestamp"]
    fmt = "%Y-%m-%d %H:%M:%S"
    span = {
        "start": ts[-30].astype(datetime).strftime(fmt),
        "end": ts[-27].astype(datetime).strftime(fmt),
    }
    return parse_incident_labels({"incidents": [span]}, interval_seconds=3600)


def test_the_default_is_auto() -> None:
    assert AutoTuneConfig().engine == "auto"
    assert TuneSettings().engine == "auto"
    with pytest.raises(ValueError, match="auto, search, profile"):
        AutoTuneConfig(engine="grid")


def test_resolve_engine_rules() -> None:
    data = _data()
    unlabeled = IncidentLabels([], []).to_ground_truth(data["timestamp"], 3600)
    labeled = _labels(data).to_ground_truth(data["timestamp"], 3600)
    assert resolve_engine(TuneSettings(), unlabeled) == ("profile", "no labels")
    engine, why = resolve_engine(TuneSettings(), labeled)
    assert engine == "search" and "labeled" in why
    engine, why = resolve_engine(TuneSettings(allowed_detector_types=["zscore"]), unlabeled)
    assert engine == "search" and "detector_types" in why
    assert resolve_engine(TuneSettings(engine="search"), unlabeled) == ("search", None)
    assert resolve_engine(TuneSettings(engine="profile"), labeled) == ("profile", None)


def test_auto_without_labels_runs_profile_and_says_why() -> None:
    data = _data()
    result = autotune_from_data(
        metric_name="demo",
        data=data,
        labels=IncidentLabels([], []),
        interval_seconds=3600,
        autotune_cfg=AutoTuneConfig(),
        direction="down",
    )
    assert result.engine == "profile"
    first = result.decision_log[0]
    assert first["stage"] == "engine" and first["message"] == "engine auto → profile: no labels"
    _out, text, _rid = emit_tuned_config(
        original_config=MetricConfig(name="demo", interval="1h", query="SELECT 1"),
        original_path=Path("metrics/demo.yml"),
        result=result,
        project_root=Path("."),
        run_id=compute_run_id(result),
    )
    assert "# ENGINE      : engine auto → profile: no labels" in text


def test_auto_with_labels_runs_search() -> None:
    data = _data()
    result = autotune_from_data(
        metric_name="demo",
        data=data,
        labels=_labels(data),
        interval_seconds=3600,
        autotune_cfg=AutoTuneConfig(folds=3),
    )
    assert result.engine == "search"
    assert result.decision_log[0]["stage"] == "engine"
    assert "search" in result.decision_log[0]["message"]


def test_an_explicit_engine_adds_no_engine_entry() -> None:
    data = _data()
    result = autotune_from_data(
        metric_name="demo",
        data=data,
        labels=IncidentLabels([], []),
        interval_seconds=3600,
        autotune_cfg=AutoTuneConfig(engine="profile"),
    )
    assert not [e for e in result.decision_log if e["stage"] == "engine"]

"""Pipeline step / status enums and small helpers."""

from __future__ import annotations

import hashlib
from enum import Enum

from detectkit.utils.json_utils import json_dumps_sorted


class PipelineStep(str, Enum):
    """Pipeline execution steps."""

    LOAD = "load"
    DETECT = "detect"
    ALERT = "alert"


class TaskStatus(str, Enum):
    """Final status of a metric run."""

    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


def make_alert_config_id(alerting_config) -> str:
    """Stable 16-char ID for an alerting config block.

    Hashes every field that affects the config's identity so that
    cosmetic edits (e.g. extra whitespace in YAML) don't reset alert
    state, but functional edits (channels, thresholds) do.
    """
    config_dict = {
        "channels": sorted(alerting_config.channels),
        "min_detectors": alerting_config.min_detectors,
        "direction": alerting_config.direction,
        "consecutive_anomalies": alerting_config.consecutive_anomalies,
        "alert_cooldown": (
            str(alerting_config.alert_cooldown) if alerting_config.alert_cooldown else None
        ),
        "cooldown_reset_on_recovery": alerting_config.cooldown_reset_on_recovery,
    }
    # The fraction rule joins the hash only when configured, so every existing
    # config keeps its id (and its alert state) byte-identical.
    anomaly_window = getattr(alerting_config, "anomaly_window", None)
    min_anomaly_share = getattr(alerting_config, "min_anomaly_share", None)
    if anomaly_window is not None or min_anomaly_share is not None:
        config_dict["anomaly_window"] = str(anomaly_window)
        config_dict["min_anomaly_share"] = min_anomaly_share
    # The detector scope (issue #160) joins it the same way: only when set.
    detectors = getattr(alerting_config, "detectors", None)
    if detectors is not None:
        config_dict["detectors"] = [str(d) for d in detectors]
    return hashlib.md5(json_dumps_sorted(config_dict).encode()).hexdigest()[:16]

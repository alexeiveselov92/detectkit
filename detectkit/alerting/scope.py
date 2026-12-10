"""Which detections an alerting block judges (issue #160).

An ``alerting:`` block may name the detectors that feed its quorum
(``detectors: [mad]`` or ``[0]``). The orchestrator filters by ``detector_id``, so
the selector is turned into the ids the detect step writes, through the same
derivation every other id reader uses (``DetectorFactory.detector_id_for_config``).
"""

from __future__ import annotations

from detectkit.config.metric_config import AlertConfig, MetricConfig
from detectkit.detectors.factory import DetectorFactory


def alert_detector_ids(
    metric_config: MetricConfig, alert_config: AlertConfig
) -> frozenset[str] | None:
    """The detector ids feeding *alert_config*'s quorum; ``None`` = all (the default)."""
    indexes = metric_config.alert_detector_indexes(alert_config)
    if indexes is None:
        return None
    return frozenset(
        DetectorFactory.detector_id_for_config(metric_config.detectors[i]) for i in indexes
    )

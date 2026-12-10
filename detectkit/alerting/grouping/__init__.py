"""Opt-in alert grouping by declared lineage (RFC 0002 phase 4).

Enabled by the project's ``correlation.alert_grouping``. The alert decision is
untouched; only dispatch changes: the alerts of one lineage family that fire in the
same ``dtk run`` reach each channel as one message led by the family total
(phase 4a), and are followed across runs as incidents (phase 4b).
"""

from detectkit.alerting.grouping.buffer import (
    AlertGroupBuffer,
    FlushResult,
    PendingAlert,
    deviation_of,
)
from detectkit.alerting.grouping.incidents import IncidentTracker
from detectkit.alerting.grouping.plan import MemberInfo, member_info, plan_alert_groups

__all__ = [
    "AlertGroupBuffer",
    "FlushResult",
    "IncidentTracker",
    "MemberInfo",
    "PendingAlert",
    "deviation_of",
    "member_info",
    "plan_alert_groups",
]

"""Composite :class:`InternalTablesManager` assembled from per-table mixins."""

from __future__ import annotations

from detectkit.database.internal_tables._alert_states import _AlertStatesMixin
from detectkit.database.internal_tables._autotune_runs import _AutotuneRunsMixin
from detectkit.database.internal_tables._datapoints import _DatapointsMixin
from detectkit.database.internal_tables._detections import _DetectionsMixin
from detectkit.database.internal_tables._incidents import _IncidentsMixin
from detectkit.database.internal_tables._links import _LinksMixin
from detectkit.database.internal_tables._maintenance import _MaintenanceMixin
from detectkit.database.internal_tables._metrics import _MetricsMixin
from detectkit.database.internal_tables._platform import _PlatformMixin
from detectkit.database.internal_tables._schema import _SchemaMixin
from detectkit.database.internal_tables._tasks import _TasksMixin


class InternalTablesManager(
    _SchemaMixin,
    _DatapointsMixin,
    _DetectionsMixin,
    _TasksMixin,
    _MetricsMixin,
    _AlertStatesMixin,
    _AutotuneRunsMixin,
    _PlatformMixin,
    _LinksMixin,
    _IncidentsMixin,
    _MaintenanceMixin,
):
    """High-level façade over a :class:`BaseDatabaseManager` for ``_dtk_*`` tables.

    The class itself adds no behaviour; each mixin owns the methods for
    one logical table. Splitting them keeps every file under ~250 lines
    and makes it obvious where to look when tracking down a bug.
    """

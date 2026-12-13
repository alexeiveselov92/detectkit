"""Detections mixin: save / load / delete operations on ``_dtk_detections``."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np

from detectkit.database.internal_tables._base import _InternalTablesBase
from detectkit.database.tables import TABLE_DETECTIONS
from detectkit.utils.datetime_utils import now_utc_naive, to_naive_utc


class _DetectionsMixin(_InternalTablesBase):
    def save_detections(
        self,
        metric_name: str,
        detector_id: str,
        detector_name: str,
        data: dict[str, np.ndarray],
        detector_params: str,
    ) -> int:
        """Persist a batch of detection results."""
        num_rows = len(data["timestamp"])
        insert_data = {
            "metric_name": np.full(num_rows, metric_name, dtype=object),
            "detector_id": np.full(num_rows, detector_id, dtype=object),
            "detector_name": np.full(num_rows, detector_name, dtype=object),
            "timestamp": data["timestamp"],
            "is_anomaly": data["is_anomaly"],
            "confidence_lower": data["confidence_lower"],
            "confidence_upper": data["confidence_upper"],
            "value": data["value"],
            "processed_value": data["processed_value"],
            "detector_params": np.full(num_rows, detector_params, dtype=object),
            "detection_metadata": data["detection_metadata"],
            "created_at": np.full(num_rows, now_utc_naive(), dtype="datetime64[ms]"),
        }
        full_table_name = self._manager.get_full_table_name(TABLE_DETECTIONS, use_internal=True)
        return self._manager.insert_batch(full_table_name, insert_data, conflict_strategy="ignore")

    def get_last_detection_timestamp(self, metric_name: str, detector_id: str) -> datetime | None:
        """Return the most recent detection timestamp for the given detector."""
        full_table_name = self._manager.get_full_table_name(TABLE_DETECTIONS, use_internal=True)
        query = f"""
        SELECT max(timestamp) AS last_ts
        FROM {full_table_name}
        WHERE metric_name = %(metric_name)s
          AND detector_id = %(detector_id)s
        """
        result = self._manager.execute_query(
            query, {"metric_name": metric_name, "detector_id": detector_id}
        )
        if not result:
            return None
        return self._normalize_max_timestamp(result[0].get("last_ts"))

    def delete_detections(
        self,
        metric_name: str,
        detector_id: str | None = None,
        from_timestamp: datetime | None = None,
        to_timestamp: datetime | None = None,
        mutations_sync: bool = False,
    ) -> int:
        """Delete detection rows for the supplied filter set.

        ``mutations_sync=True`` waits for the delete to be fully applied before
        returning (on ClickHouse it adds ``SETTINGS mutations_sync = 1``; SQL
        backends are always synchronous). The default keeps the async behaviour
        used by the ``--full-refresh`` hot path. The ``dtk clean`` command
        passes ``True`` so a follow-up dry-run reflects the deletion immediately.
        """
        full_table_name = self._manager.get_full_table_name(TABLE_DETECTIONS, use_internal=True)

        where_parts = ["metric_name = %(metric_name)s"]
        params: dict[str, Any] = {"metric_name": metric_name}
        if detector_id:
            where_parts.append("detector_id = %(detector_id)s")
            params["detector_id"] = detector_id
        if from_timestamp:
            where_parts.append("timestamp >= %(from_timestamp)s")
            params["from_timestamp"] = from_timestamp
        if to_timestamp:
            where_parts.append("timestamp < %(to_timestamp)s")
            params["to_timestamp"] = to_timestamp

        return self._manager.delete_rows(
            full_table_name, " AND ".join(where_parts), params, sync=mutations_sync
        )

    def list_detector_ids(self, metric_name: str) -> dict[str, int]:
        """Return ``{detector_id: row_count}`` for every detector stored for a metric.

        Used by ``dtk clean`` to spot detector results left behind after a
        config change altered the detector hash (see ``get_detector_id``).
        """
        full_table_name = self._manager.get_full_table_name(TABLE_DETECTIONS, use_internal=True)
        query = f"""
        SELECT detector_id, count(*) AS cnt
        FROM {full_table_name}
        WHERE metric_name = %(metric_name)s
        GROUP BY detector_id
        """
        result = self._manager.execute_query(query, {"metric_name": metric_name})
        return {row["detector_id"]: int(row["cnt"]) for row in result if row.get("detector_id")}

    def load_detections(
        self,
        metric_name: str,
        detector_id: str | None = None,
        from_timestamp: datetime | None = None,
        to_timestamp: datetime | None = None,
    ) -> list[dict]:
        """Load detection rows for *metric_name* in the ``[from, to)`` range.

        Returns one flat dict per ``(detector_id, timestamp)`` row, ascending by
        timestamp. Numeric Nullable columns pass through unchanged (``None``
        stays ``None``); ``is_anomaly`` is coerced to ``bool`` and ``timestamp``
        is normalised to naive UTC. Mirrors :meth:`load_datapoints`.
        """
        full_table_name = self._manager.get_full_table_name(TABLE_DETECTIONS, use_internal=True)

        where_parts = ["metric_name = %(metric_name)s"]
        params: dict[str, Any] = {"metric_name": metric_name}
        if detector_id:
            where_parts.append("detector_id = %(detector_id)s")
            params["detector_id"] = detector_id
        if from_timestamp:
            where_parts.append("timestamp >= %(from_timestamp)s")
            params["from_timestamp"] = from_timestamp
        if to_timestamp:
            where_parts.append("timestamp < %(to_timestamp)s")
            params["to_timestamp"] = to_timestamp

        query = f"""
        SELECT
            timestamp,
            detector_id,
            detector_name,
            is_anomaly,
            confidence_lower,
            confidence_upper,
            value,
            processed_value,
            detector_params,
            detection_metadata
        FROM {full_table_name}{self._manager.final_modifier}
        WHERE {" AND ".join(where_parts)}
        ORDER BY timestamp, detector_id
        """
        results = self._manager.execute_query(query, params=params)

        return [
            {
                "timestamp": to_naive_utc(row["timestamp"]),
                "detector_id": row["detector_id"],
                "detector_name": row["detector_name"],
                "is_anomaly": bool(row["is_anomaly"]),
                "confidence_lower": row["confidence_lower"],
                "confidence_upper": row["confidence_upper"],
                "value": row["value"],
                "processed_value": row["processed_value"],
                "detector_params": row["detector_params"],
                "detection_metadata": row["detection_metadata"],
            }
            for row in results
        ]

    def load_detections_many(
        self,
        metric_names: list[str],
        detector_ids: list[str] | None,
        from_timestamp: datetime,
        to_timestamp: datetime,
    ) -> dict[str, list[dict]]:
        """Detection rows of several metrics over ``[from, to)`` in one query.

        The batched twin of :meth:`load_detections`: the same flat rows (dedup-read
        the same way), grouped by metric, each list ascending by
        ``(timestamp, detector_id)``. *detector_ids*, when given, narrows the read to
        those ids; a detector id is a hash of the detector's config, so two metrics
        can share one, and the caller still picks each metric's own ids from its list.
        """
        if not metric_names:
            return {}
        full_table_name = self._manager.get_full_table_name(TABLE_DETECTIONS, use_internal=True)
        where_parts = [
            "metric_name IN %(metric_names)s",
            "timestamp >= %(from_timestamp)s",
            "timestamp < %(to_timestamp)s",
        ]
        params: dict[str, Any] = {
            "metric_names": tuple(metric_names),
            "from_timestamp": from_timestamp,
            "to_timestamp": to_timestamp,
        }
        if detector_ids:
            where_parts.append("detector_id IN %(detector_ids)s")
            params["detector_ids"] = tuple(sorted(set(detector_ids)))
        query = f"""
        SELECT
            metric_name,
            timestamp,
            detector_id,
            detector_name,
            is_anomaly,
            confidence_lower,
            confidence_upper,
            value,
            processed_value,
            detector_params,
            detection_metadata
        FROM {full_table_name}{self._manager.final_modifier}
        WHERE {" AND ".join(where_parts)}
        ORDER BY metric_name, timestamp, detector_id
        """
        grouped: dict[str, list[dict]] = {name: [] for name in metric_names}
        for row in self._manager.execute_query(query, params=params):
            rows = grouped.get(str(row["metric_name"]))
            if rows is None:
                continue
            rows.append(
                {
                    "timestamp": to_naive_utc(row["timestamp"]),
                    "detector_id": row["detector_id"],
                    "detector_name": row["detector_name"],
                    "is_anomaly": bool(row["is_anomaly"]),
                    "confidence_lower": row["confidence_lower"],
                    "confidence_upper": row["confidence_upper"],
                    "value": row["value"],
                    "processed_value": row["processed_value"],
                    "detector_params": row["detector_params"],
                    "detection_metadata": row["detection_metadata"],
                }
            )
        return grouped

    def get_recent_detections(
        self,
        metric_name: str,
        last_point: datetime,
        num_points: int,
        created_after: datetime | None = None,
    ) -> list[dict]:
        """Return the latest *num_points* timestamps with all per-detector rows.

        The result groups rows per timestamp so callers can evaluate the
        consecutive-anomaly logic without re-fanning the data themselves.
        """
        full_table_name = self._manager.get_full_table_name(TABLE_DETECTIONS, use_internal=True)

        params: dict[str, Any] = {
            "metric_name": metric_name,
            "last_point": last_point,
            "num_points": num_points,
        }
        created_filter = ""
        if created_after is not None:
            created_filter = "AND created_at > %(created_after)s"
            params["created_after"] = created_after

        timestamps_query = f"""
        SELECT DISTINCT timestamp
        FROM {full_table_name}
        WHERE metric_name = %(metric_name)s
          AND timestamp <= %(last_point)s
          {created_filter}
        ORDER BY timestamp DESC
        LIMIT %(num_points)s
        """
        timestamp_results = self._manager.execute_query(timestamps_query, params=params)
        if not timestamp_results:
            return []

        timestamps = [row["timestamp"] for row in timestamp_results]

        detections_query = f"""
        SELECT
            timestamp,
            detector_id,
            detector_name,
            detector_params,
            detection_metadata,
            is_anomaly,
            confidence_lower,
            confidence_upper,
            value
        FROM {full_table_name}
        WHERE metric_name = %(metric_name)s
          AND timestamp IN %(timestamps)s
        ORDER BY timestamp DESC, detector_id
        """
        detection_results = self._manager.execute_query(
            detections_query,
            params={
                "metric_name": metric_name,
                "timestamps": tuple(timestamps),
            },
        )
        if not detection_results:
            return []

        grouped: dict[str, dict] = {}
        for row in detection_results:
            ts = row["timestamp"]
            if isinstance(ts, str):
                ts_key, ts_value = ts, ts
            else:
                ts = to_naive_utc(ts)
                ts_key, ts_value = ts.isoformat(), ts

            if ts_key not in grouped:
                grouped[ts_key] = {
                    "timestamp": ts_value,
                    "detector_ids": [],
                    "detector_names": [],
                    "detector_params_list": [],
                    "detection_metadata_list": [],
                    "is_anomaly_flags": [],
                    "confidence_lowers": [],
                    "confidence_uppers": [],
                    # value is identical for all detectors at this timestamp
                    "value": row["value"],
                }

            entry = grouped[ts_key]
            entry["detector_ids"].append(row["detector_id"])
            entry["detector_names"].append(row["detector_name"])
            entry["detector_params_list"].append(row["detector_params"])
            entry["detection_metadata_list"].append(row.get("detection_metadata"))
            entry["is_anomaly_flags"].append(row["is_anomaly"])
            entry["confidence_lowers"].append(row["confidence_lower"])
            entry["confidence_uppers"].append(row["confidence_upper"])

        return [grouped[k] for k in sorted(grouped.keys(), reverse=True)]

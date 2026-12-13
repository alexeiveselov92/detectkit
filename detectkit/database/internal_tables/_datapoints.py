"""Datapoints mixin: save / load / delete operations on ``_dtk_datapoints``."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np

from detectkit.database.internal_tables._base import _InternalTablesBase
from detectkit.database.tables import TABLE_DATAPOINTS
from detectkit.utils.datetime_utils import now_utc_naive, to_naive_utc


class _DatapointsMixin(_InternalTablesBase):
    def save_datapoints(
        self,
        metric_name: str,
        data: dict[str, np.ndarray],
        interval_seconds: int,
        seasonality_columns: list[str],
    ) -> int:
        """Insert a batch of metric datapoints. Duplicates are ignored."""
        num_rows = len(data["timestamp"])
        insert_data = {
            "metric_name": np.full(num_rows, metric_name, dtype=object),
            "timestamp": data["timestamp"],
            "value": data["value"],
            "seasonality_data": data["seasonality_data"],
            "interval_seconds": np.full(num_rows, interval_seconds, dtype=np.int32),
            "seasonality_columns": np.full(num_rows, ",".join(seasonality_columns), dtype=object),
            "created_at": np.full(num_rows, now_utc_naive(), dtype="datetime64[ms]"),
        }
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)
        return self._manager.insert_batch(full_table_name, insert_data, conflict_strategy="ignore")

    def get_last_datapoint_timestamp(self, metric_name: str) -> datetime | None:
        """Return the most recent timestamp stored for *metric_name*, if any."""
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)
        last_ts = self._manager.get_last_timestamp(full_table_name, metric_name)
        return self._normalize_max_timestamp(last_ts)

    def get_first_datapoint_timestamp(self, metric_name: str) -> datetime | None:
        """Return the earliest timestamp stored for *metric_name*, if any."""
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)
        query = f"""
        SELECT min(timestamp) AS first_ts
        FROM {full_table_name}
        WHERE metric_name = %(metric_name)s
        """
        result = self._manager.execute_query(query, {"metric_name": metric_name})
        if not result:
            return None
        # ClickHouse min() over an empty selection yields the epoch sentinel
        # rather than NULL; _normalize_max_timestamp maps that back to None.
        return self._normalize_max_timestamp(result[0].get("first_ts"))

    def get_value_at(self, metric_name: str, timestamp: datetime) -> float | None:
        """Return the stored ``value`` for an exact timestamp.

        Returns ``None`` if there is no row at that timestamp **or** the
        row's value is NULL/NaN — i.e. ``None`` means "no real datapoint".
        Used by the ``no_data_alert`` decision path.
        """
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)
        query = f"""
        SELECT value
        FROM {full_table_name}
        WHERE metric_name = %(metric_name)s AND timestamp = %(timestamp)s
        LIMIT 1
        """
        results = self._manager.execute_query(
            query, params={"metric_name": metric_name, "timestamp": timestamp}
        )
        if not results:
            return None
        value = results[0].get("value")
        if value is None:
            return None
        try:
            value_f = float(value)
        except (TypeError, ValueError):
            return None
        if np.isnan(value_f):
            return None
        return value_f

    def load_datapoints(
        self,
        metric_name: str,
        from_timestamp: datetime | None = None,
        to_timestamp: datetime | None = None,
    ) -> dict[str, np.ndarray]:
        """Load datapoints for *metric_name* in the [from, to) range."""
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)

        where_parts = ["metric_name = %(metric_name)s"]
        params: dict[str, Any] = {"metric_name": metric_name}
        if from_timestamp:
            where_parts.append("timestamp >= %(from_timestamp)s")
            params["from_timestamp"] = from_timestamp
        if to_timestamp:
            where_parts.append("timestamp < %(to_timestamp)s")
            params["to_timestamp"] = to_timestamp

        query = f"""
        SELECT timestamp, value, seasonality_data, seasonality_columns
        FROM {full_table_name}
        WHERE {" AND ".join(where_parts)}
        ORDER BY timestamp
        """
        results = self._manager.execute_query(query, params=params)

        if not results:
            return {
                "timestamp": np.array([], dtype="datetime64[ms]"),
                "value": np.array([], dtype=np.float64),
                "seasonality_data": np.array([], dtype=object),
                "seasonality_columns": [],
            }

        timestamps = [to_naive_utc(row["timestamp"]) for row in results]
        values = [row["value"] for row in results]
        seasonality = [row["seasonality_data"] for row in results]

        seasonality_columns_str = results[0].get("seasonality_columns", "") or ""
        seasonality_columns = [c.strip() for c in seasonality_columns_str.split(",") if c.strip()]

        return {
            "timestamp": np.array(timestamps, dtype="datetime64[ms]"),
            "value": np.array(values, dtype=np.float64),
            "seasonality_data": np.array(seasonality, dtype=object),
            "seasonality_columns": seasonality_columns,
        }

    def get_last_datapoint_timestamps(self, metric_names: list[str]) -> dict[str, datetime]:
        """The newest stored timestamp of each of *metric_names* in one query.

        The batched twin of :meth:`get_last_datapoint_timestamp`; a metric with no
        rows is absent from the result.
        """
        if not metric_names:
            return {}
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)
        query = f"""
        SELECT metric_name, max(timestamp) AS last_ts
        FROM {full_table_name}
        WHERE metric_name IN %(metric_names)s
        GROUP BY metric_name
        """
        rows = self._manager.execute_query(query, {"metric_names": tuple(metric_names)})
        out: dict[str, datetime] = {}
        for row in rows:
            last = self._normalize_max_timestamp(row.get("last_ts"))
            if last is not None:
                out[str(row["metric_name"])] = last
        return out

    def load_datapoint_values(
        self,
        metric_names: list[str],
        from_timestamp: datetime,
        to_timestamp: datetime,
    ) -> dict[str, dict[str, np.ndarray]]:
        """``timestamp`` + ``value`` of several metrics over ``[from, to)`` in one query.

        The batched, values-only twin of :meth:`load_datapoints` (same rows, same
        order, no seasonality columns), for reads that scan a whole project at once:
        one round trip instead of one per metric. Every requested metric gets an
        entry, empty when it has no rows in the range.
        """
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)
        query = f"""
        SELECT metric_name, timestamp, value
        FROM {full_table_name}
        WHERE metric_name IN %(metric_names)s
          AND timestamp >= %(from_timestamp)s
          AND timestamp < %(to_timestamp)s
        ORDER BY metric_name, timestamp
        """
        rows = (
            self._manager.execute_query(
                query,
                {
                    "metric_names": tuple(metric_names),
                    "from_timestamp": from_timestamp,
                    "to_timestamp": to_timestamp,
                },
            )
            if metric_names
            else []
        )
        grouped: dict[str, tuple[list[datetime], list[Any]]] = {n: ([], []) for n in metric_names}
        for row in rows:
            bucket = grouped.get(str(row["metric_name"]))
            if bucket is not None:
                bucket[0].append(to_naive_utc(row["timestamp"]))
                bucket[1].append(row["value"])
        return {
            name: {
                "timestamp": np.array(ts, dtype="datetime64[ms]"),
                "value": np.array(values, dtype=np.float64),
            }
            for name, (ts, values) in grouped.items()
        }

    def delete_datapoints(
        self,
        metric_name: str,
        from_timestamp: datetime | None = None,
        to_timestamp: datetime | None = None,
    ) -> int:
        """Delete datapoints for *metric_name* over the matching range.

        Returns the number of rows deleted when the backend reports it (SQL
        backends); ClickHouse mutations are asynchronous and report 0.
        """
        full_table_name = self._manager.get_full_table_name(TABLE_DATAPOINTS, use_internal=True)

        where_parts = ["metric_name = %(metric_name)s"]
        params: dict[str, Any] = {"metric_name": metric_name}
        if from_timestamp:
            where_parts.append("timestamp >= %(from_timestamp)s")
            params["from_timestamp"] = from_timestamp
        if to_timestamp:
            where_parts.append("timestamp < %(to_timestamp)s")
            params["to_timestamp"] = to_timestamp

        return self._manager.delete_rows(full_table_name, " AND ".join(where_parts), params)

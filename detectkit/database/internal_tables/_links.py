"""Learned-links mixin: ``_dtk_metric_links`` (RFC 0002 phase 3a).

The table belongs to ``dtk correlate``, not the pipeline: :meth:`ensure_links_table`
is called only by that command, and :meth:`ensure_tables` never creates it, so a
project that never learns links gets no new table. Every reader checks
:meth:`links_table_exists` first and treats a missing table as "no links".
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

import numpy as np

from detectkit.database.internal_tables._base import _InternalTablesBase
from detectkit.database.tables import TABLE_METRIC_LINKS, get_metric_links_table_model
from detectkit.utils.datetime_utils import now_utc_naive


class _LinksMixin(_InternalTablesBase):
    def _links_full_name(self) -> str:
        return self._manager.get_full_table_name(TABLE_METRIC_LINKS, use_internal=True)

    def links_table_exists(self) -> bool:
        return bool(
            self._manager.table_exists(TABLE_METRIC_LINKS, schema=self._manager.internal_location)
        )

    def ensure_links_table(self) -> None:
        """Create ``_dtk_metric_links`` if it doesn't exist yet (idempotent)."""
        full_table_name = self._links_full_name()
        table_model = get_metric_links_table_model()
        self._manager.register_table(full_table_name, table_model)
        if not self.links_table_exists():
            self._manager.create_table(full_table_name, table_model, if_not_exists=True)

    def replace_metric_links(self, links: Iterable[Any]) -> int:
        """Replace the whole learned set with *links* (objects shaped like ``Link``)."""
        full_table_name = self._links_full_name()
        self._manager.delete_rows(full_table_name, "metric_name IS NOT NULL", None, sync=True)
        rows = list(links)
        if not rows:
            return 0
        now = now_utc_naive()

        def ts(values: list[datetime]) -> np.ndarray:
            return np.array(values, dtype="datetime64[ms]")

        data = {
            "metric_name": np.array([r.metric for r in rows], dtype=object),
            "linked_metric": np.array([r.linked_metric for r in rows], dtype=object),
            "share": np.array([r.share for r in rows], dtype=np.float64),
            "lift": np.array([r.lift for r in rows], dtype=np.float64),
            "p_value": np.array([r.p_value for r in rows], dtype=np.float64),
            "episodes": np.array([r.episodes for r in rows], dtype=np.int32),
            "co_episodes": np.array([r.co_episodes for r in rows], dtype=np.int32),
            "lag_seconds": np.array([r.lag_seconds for r in rows], dtype=object),
            "window_start": ts([r.window_start for r in rows]),
            "window_end": ts([r.window_end for r in rows]),
            "created_at": ts([now] * len(rows)),
        }
        return self._manager.insert_batch(full_table_name, data, conflict_strategy="ignore")

    def load_metric_links(self) -> list[dict[str, Any]]:
        """Every learned link (latest version of each pair); ``[]`` without the table."""
        if not self.links_table_exists():
            return []
        rows = self._manager.execute_query(
            f"SELECT * FROM {self._links_full_name()}{self._manager.final_modifier} "
            "ORDER BY metric_name, linked_metric",
            None,
        )
        latest: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:  # SQL backends upsert in place; ClickHouse FINAL dedups — belt and braces
            key = (row["metric_name"], row["linked_metric"])
            if key not in latest or row["created_at"] > latest[key]["created_at"]:
                latest[key] = row
        return [latest[k] for k in sorted(latest)]

    def count_metric_links(self, metric_name: str) -> int:
        """Links with *metric_name* on either side (``dtk clean``'s dry-run report)."""
        if not self.links_table_exists():
            return 0
        result = self._manager.execute_query(
            f"SELECT count(*) AS cnt FROM {self._links_full_name()} "
            "WHERE metric_name = %(m)s OR linked_metric = %(m)s",
            {"m": metric_name},
        )
        return int(result[0]["cnt"]) if result else 0

    def purge_metric_links(self, metric_name: str) -> None:
        """Delete the links with *metric_name* on either side."""
        if not self.links_table_exists():
            return
        self._manager.delete_rows(
            self._links_full_name(),
            "metric_name = %(m)s OR linked_metric = %(m)s",
            {"m": metric_name},
            sync=True,
        )

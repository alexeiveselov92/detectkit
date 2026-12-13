"""Reads shared by every viewer until the pipeline writes again.

A chart, the Incidents list or an overview row is a pure function of the stored
``_dtk_*`` rows, the metric's config and the range. The rows move only when a run
touches the metric, and every run takes and releases a lock row per metric in
``_dtk_tasks`` — so that table's latest ``updated_at`` per metric is a free version
number for everything stored about it.

:class:`ReadMemo` (one per :class:`~detectkit.control.project.ProjectHandle`) keeps
computed answers keyed by that version. Ten people opening the same page get one
computation; the next one comes after the next run. Three limits keep it honest:

- the activity stamps themselves are re-read at most every
  :data:`ACTIVITY_TTL_SECONDS` (one ``GROUP BY`` over a small table);
- a range that ends *now* slides with the clock even when nothing was written, so
  an answer is kept at most :data:`MAX_AGE_SECONDS`;
- at most :data:`MAX_ENTRIES` answers per project, least recently used dropped.

Two viewers asking for the same thing at once compute it once: the second waits on
that key and takes the first one's answer. A config edit replaces the config object
(``ProjectHandle.replace_metrics``), and the object's identity is part of every key.
When the stamps can't be read (no ``_dtk_tasks`` yet, a stub manager) nothing is
cached beyond :data:`MAX_AGE_SECONDS`.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable
from typing import Any, TypeVar

ACTIVITY_TTL_SECONDS = 15.0
MAX_AGE_SECONDS = 300.0
MAX_ENTRIES = 256

T = TypeVar("T")


class ReadMemo:
    """Computed reads of one project, keyed by the pipeline activity they depend on."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()
        self._key_locks: dict[Hashable, threading.Lock] = {}
        self._activity: tuple[float, dict[str, str]] | None = None
        self._activity_lock = threading.Lock()

    # -- the version: when the pipeline last touched each metric --------------------
    def activity(self, read: Callable[[], dict[str, Any]]) -> dict[str, str]:
        """Each metric's last-activity stamp, re-read at most every ACTIVITY_TTL_SECONDS.

        ``read`` returns ``{metric: datetime}``; a failing read counts as "unknown"
        (an empty mapping), so the caller falls back to the age limit alone.
        """
        now = self._clock()
        with self._activity_lock:
            cached = self._activity
            if cached is not None and now - cached[0] < ACTIVITY_TTL_SECONDS:
                return cached[1]
            try:
                stamps = {str(k): str(v) for k, v in read().items()}
            except Exception:  # noqa: BLE001 - no stamps: rely on the age limit
                stamps = {}
            self._activity = (now, stamps)
            return stamps

    def set_activity(self, stamps: dict[str, Any]) -> None:
        """Adopt stamps someone just read (the serve warm-up), so its answers match."""
        with self._activity_lock:
            self._activity = (self._clock(), {str(k): str(v) for k, v in stamps.items()})

    def forget_activity(self) -> None:
        """Re-read the stamps on the next call (after this process wrote state)."""
        with self._activity_lock:
            self._activity = None

    # -- the answers ---------------------------------------------------------------
    def get(
        self,
        key: Hashable,
        stamps: dict[str, str],
        names: Iterable[str] | None,
        compute: Callable[[], T],
    ) -> T:
        """``compute()``'s answer for ``key`` at the current activity of ``names``.

        ``names=None`` means the answer depends on every metric (an events scan).
        """
        if names is None:
            if not stamps:
                return compute()  # no version to key on: never serve a guess
            version: Hashable = tuple(sorted(stamps.items()))
        else:
            version = tuple(stamps.get(n) for n in names)
            if any(v is None for v in version):
                return compute()  # a metric no run has touched has no version yet
        full: Hashable = (key, version)
        hit = self._fresh(full)
        if hit is not None:
            return hit[1]  # type: ignore[no-any-return]
        with self._lock:
            key_lock = self._key_locks.setdefault(full, threading.Lock())
        with key_lock:
            hit = self._fresh(full)  # a viewer computing the same key just finished
            if hit is not None:
                return hit[1]  # type: ignore[no-any-return]
            value = compute()
            with self._lock:
                self._entries[full] = (self._clock(), value)
                self._entries.move_to_end(full)
                while len(self._entries) > MAX_ENTRIES:
                    old, _ = self._entries.popitem(last=False)
                    self._key_locks.pop(old, None)
                if len(self._key_locks) > 4 * MAX_ENTRIES:  # keys whose answers aged out
                    self._key_locks = {
                        k: v for k, v in self._key_locks.items() if k in self._entries
                    }
            return value

    def _fresh(self, full: Hashable) -> tuple[float, Any] | None:
        with self._lock:
            hit = self._entries.get(full)
            if hit is None:
                return None
            if self._clock() - hit[0] >= MAX_AGE_SECONDS:
                del self._entries[full]
                return None
            self._entries.move_to_end(full)
            return hit

    def clear(self) -> None:
        """Forget every answer and the stamps (tests; a forced refresh)."""
        with self._lock:
            self._entries.clear()
            self._key_locks.clear()
        self.forget_activity()

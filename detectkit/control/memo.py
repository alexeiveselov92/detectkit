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
- one answer per key: a newer version replaces the older one at once (a run every
  ten minutes would otherwise pile up old charts until the count limit);
- at most :data:`MAX_ENTRIES` answers and about ``max_bytes`` of them per project
  (:data:`MAX_BYTES` by default; ``dtk serve --read-cache-mb``), least recently used
  dropped. The size is an estimate of the Python objects (:func:`approx_size`).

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
MAX_BYTES = 256 * 2**20

# rough CPython object sizes, enough to keep the budget honest
_SCALAR = 32
_CONTAINER = 64
_SLOT = 8

T = TypeVar("T")


def approx_size(value: Any) -> int:
    """An estimate of the memory *value* holds, walking dicts, lists and tuples."""
    total = 0
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            total += _CONTAINER + 2 * _SLOT * len(item)
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            total += _CONTAINER + _SLOT * len(item)
            stack.extend(item)
        elif isinstance(item, str):
            total += 49 + len(item)
        elif item is None or isinstance(item, bool):
            continue  # shared singletons
        else:
            total += _SCALAR
    return total


class _Entry:
    __slots__ = ("version", "at", "value", "size")

    def __init__(self, version: Hashable, at: float, value: Any, size: int) -> None:
        self.version = version
        self.at = at
        self.value = value
        self.size = size


class ReadMemo:
    """Computed reads of one project, keyed by the pipeline activity they depend on."""

    def __init__(
        self, clock: Callable[[], float] = time.monotonic, max_bytes: int = MAX_BYTES
    ) -> None:
        self._clock = clock
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, _Entry] = OrderedDict()
        self._bytes = 0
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
        hit = self._fresh(key, version)
        if hit is not None:
            return hit.value  # type: ignore[no-any-return]
        with self._lock:
            key_lock = self._key_locks.setdefault(key, threading.Lock())
        with key_lock:
            hit = self._fresh(key, version)  # a viewer computing the same key just finished
            if hit is not None:
                return hit.value  # type: ignore[no-any-return]
            value = compute()
            size = approx_size(value)
            with self._lock:
                self._drop(key)  # an older version of this answer goes now
                if size <= self.max_bytes:
                    self._entries[key] = _Entry(version, self._clock(), value, size)
                    self._bytes += size
                self._trim()
            return value

    @property
    def size(self) -> int:
        """The estimated bytes held now."""
        with self._lock:
            return self._bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _fresh(self, key: Hashable, version: Hashable) -> _Entry | None:
        with self._lock:
            hit = self._entries.get(key)
            if hit is None:
                return None
            if hit.version != version or self._clock() - hit.at >= MAX_AGE_SECONDS:
                self._drop(key)
                return None
            self._entries.move_to_end(key)
            return hit

    def _drop(self, key: Hashable) -> None:
        old = self._entries.pop(key, None)
        if old is not None:
            self._bytes -= old.size

    def _trim(self) -> None:
        """Expired answers out, then the least recently used past either limit."""
        now = self._clock()
        for key in [k for k, e in self._entries.items() if now - e.at >= MAX_AGE_SECONDS]:
            self._drop(key)
        while self._entries and (len(self._entries) > MAX_ENTRIES or self._bytes > self.max_bytes):
            key, old = self._entries.popitem(last=False)
            self._bytes -= old.size
        if len(self._key_locks) > 4 * MAX_ENTRIES:  # keys whose answers went
            self._key_locks = {k: v for k, v in self._key_locks.items() if k in self._entries}

    def clear(self) -> None:
        """Forget every answer and the stamps (tests; a forced refresh)."""
        with self._lock:
            self._entries.clear()
            self._key_locks.clear()
            self._bytes = 0
        self.forget_activity()

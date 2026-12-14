"""The platform overview's server-side cache (RFC 0001 phase 4b·2).

Without it, every page load fetched one status row per metric and the database
recomputed each row for every viewer. On a big project the table filled in row by
row, from empty, every time. Here the server keeps the last known row of each
metric per window and refreshes it in the background:

- one cheap query per pass (``get_metric_activity``: the latest ``_dtk_tasks``
  update per metric, which every ``dtk run`` bumps) tells which metrics ran since
  their row was built;
- only those rows are rebuilt, plus any older than :data:`MAX_AGE_SECONDS` (the
  freshness and health fields depend on the clock);
- a rebuilt row that came out identical keeps its sequence number, so a client
  asking ``since=<cursor>`` receives only what actually changed.

A window (a preset, any duration, an absolute range) is warmed once somebody
asks for it, and is dropped after ``idle_seconds`` without a request, or for a
newer one past ``max_windows`` of them. The ``warm_windows`` (by default
:data:`WARM_WINDOW`, the page's default) are always warm. All three are
``dtk serve`` flags (``--overview-windows`` / ``--overview-idle`` /
``--overview-max-windows``). Each project has its own thread. Every row is built through
``control.queries.get_metric_status``, the same read behind ``/status`` and the
MCP tool, under the project's lock, so API requests interleave with the warm-up.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from detectkit.control import queries as q
from detectkit.control.errors import InvalidRequestError, NotReadyError
from detectkit.control.project import ProjectHandle
from detectkit.control.registry import ProjectRegistry
from detectkit.control.time_range import WindowError, parse_window
from detectkit.utils.datetime_utils import now_utc_naive

#: The page's default range, kept warm unless ``--overview-windows`` says otherwise.
WARM_WINDOW = "7d"
#: At most this many metric charts are computed ahead per pass (the rest on demand).
WARM_CHARTS_MAX = 100

_UNIT_SECONDS = {"min": 60, "h": 3600, "d": 86400, "w": 7 * 86400}


def page_chart_window(window: str) -> str | None:
    """The window a metric page loads its chart at for ``window``: three times as long.

    Spelled as the page spells it (``range.ts`` ``durationText``), so a warmed chart
    and the page's request share one key: ``7d`` → ``3w``, ``24h`` → ``3d``,
    ``30d`` → ``90d``. ``None`` for anything else (``all``, an absolute range).
    """
    m = re.fullmatch(r"(\d+)(min|h|d|w)", window)
    if not m:
        return None
    seconds = int(m.group(1)) * _UNIT_SECONDS[m.group(2)] * 3
    week, day, hour = 7 * 86400, 86400, 3600
    if seconds % week == 0 and seconds >= 2 * week and seconds % (30 * day) != 0:
        return f"{seconds // week}w"
    if seconds % day == 0 and seconds > day:
        return f"{seconds // day}d"
    if seconds % hour == 0:
        return f"{seconds // hour}h"
    return f"{max(1, round(seconds / 60))}min"


MAX_AGE_SECONDS = 300.0
#: Defaults of ``--overview-idle`` (seconds) and ``--overview-max-windows``: a window
#: opened on demand goes after an idle hour, the least wanted one past 8 of them.
IDLE_SECONDS = 3600.0
MAX_WINDOWS = 8


@dataclass
class _Entry:
    key: tuple[str, str]  # (last pipeline activity, config fingerprint)
    built_at: float
    seq: int
    digest: str
    row: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class _Board:
    """One window's rows for one project."""

    window: str
    last_wanted: float
    seq: int = 0
    entries: dict[str, _Entry] = field(default_factory=dict)


def _digest(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fingerprint(handle: ProjectHandle, name: str) -> str:
    entry = handle.metrics_by_name.get(name)
    if entry is None:
        return ""
    return hashlib.sha256(entry[1].model_dump_json().encode("utf-8")).hexdigest()[:16]


class ProjectOverview:
    """The cached overview rows of one project, kept warm by one thread."""

    def __init__(
        self,
        handle: ProjectHandle,
        *,
        refresh_seconds: float,
        log: Callable[[str], None],
        clock: Callable[[], float] = time.monotonic,
        warm_windows: tuple[str, ...] = (WARM_WINDOW,),
        idle_seconds: float = IDLE_SECONDS,
        max_windows: int = MAX_WINDOWS,
    ) -> None:
        self.handle = handle
        self.refresh_seconds = refresh_seconds
        self.warm_windows = tuple(dict.fromkeys(warm_windows))
        self.idle_seconds = idle_seconds
        self.max_windows = max_windows
        self._log = log
        self._clock = clock
        self._lock = threading.Lock()
        self._boards: dict[str, _Board] = {w: _Board(w, clock()) for w in self.warm_windows}
        # each metric's activity stamp when its pages were last computed ahead
        self._warmed: dict[str, str | None] = {}
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ── reads ────────────────────────────────────────────────────────────

    def snapshot(self, window: str, since: int | None = None) -> dict[str, Any]:
        """The window's known rows (all of them, or those changed after *since*)."""
        try:  # any window the status route takes: a preset, 14d, an absolute range
            parse_window(window, now_utc_naive())
        except WindowError as exc:
            raise InvalidRequestError(str(exc)) from exc
        if since is not None and since < 0:
            raise InvalidRequestError("since must be a cursor returned by this route (>= 0)")
        now = self._clock()
        with self._lock:
            board = self._boards.get(window)
            if board is None:
                self._make_room()
                board = self._boards[window] = _Board(window, now)
                self._wake.set()  # warm the new window now, not at the next tick
            board.last_wanted = now
            floor = since or 0
            if since is not None and since > board.seq:
                floor = 0  # a cursor from before a restart: start over
            names = sorted(self.handle.metric_names)
            rows: list[dict[str, Any]] = []
            errors: dict[str, str] = {}
            pending: list[str] = []
            for name in names:
                entry = board.entries.get(name)
                if entry is None:
                    pending.append(name)
                    continue
                if entry.seq <= floor:
                    continue
                if entry.error is not None:
                    errors[name] = entry.error
                elif entry.row is not None:
                    rows.append(entry.row)
            return {
                "window": window,
                "cursor": board.seq,
                "full": floor == 0,
                "rows": rows,
                "errors": errors,
                "pending": pending,
                "complete": not pending,
                "metrics": len(names),
                "refresh_seconds": self.refresh_seconds,
                "generated_at": now_utc_naive().isoformat(timespec="seconds") + "Z",
            }

    def _make_room(self) -> None:
        """Drop the least recently wanted on-demand window once ``max_windows`` are kept."""
        others = [b for w, b in self._boards.items() if w not in self.warm_windows]
        while others and len(others) >= self.max_windows:
            oldest = min(others, key=lambda b: b.last_wanted)
            del self._boards[oldest.window]
            others.remove(oldest)

    # ── the warm-up ──────────────────────────────────────────────────────

    def refresh_once(self) -> int:
        """One pass over every wanted window; returns how many rows changed."""
        handle = self.handle
        if not handle.refresh_ready() or handle.internal is None:
            return 0  # no state yet: this tick's probe is what heals a cold start
        try:
            with handle.lock:
                activity = handle.internal.get_metric_activity()
        except Exception as exc:  # noqa: BLE001 - a missing table / a blip: try next tick
            self._log(f"  [serve] overview: activity read failed: {type(exc).__name__}: {exc}")
            return 0
        handle.memo.set_activity(activity)  # the shared reads key on the same stamps
        now = self._clock()
        with self._lock:
            for window in [w for w in self._boards if w not in self.warm_windows]:
                if now - self._boards[window].last_wanted > self.idle_seconds:
                    del self._boards[window]
            # The most recently wanted window first: that's the one somebody is looking at.
            boards = sorted(self._boards.values(), key=lambda b: -b.last_wanted)
        changed = 0
        for board in boards:
            for name in self._work(board, activity, now):
                if self._stop.is_set():
                    return changed
                changed += self._rebuild(board, name, activity)
        self._warm_pages(activity, [b.window for b in boards])
        return changed

    def _warm_pages(self, activity: dict[str, Any], windows: list[str]) -> None:
        """Compute what a page asks for next, once per run, before anybody asks.

        After the pipeline touched a metric, its chart (at the range the page loads
        for a window: three times as long) and the project's incidents are computed
        here, into the handle's shared reads (``control/memo.py``), so the first
        viewer gets them ready instead of waiting. Only what moved since the last
        pass; at most :data:`WARM_CHARTS_MAX` charts per pass.
        """
        stamps = {k: str(v) for k, v in activity.items()}
        moved = sorted(n for n in self.handle.metric_names if self._warmed.get(n) != stamps.get(n))
        if not moved:
            return
        chart_windows = [w for w in (page_chart_window(w) for w in windows) if w]
        # the Incidents page reads the range; a chart's events line reads its wider one
        for window in dict.fromkeys(windows + chart_windows):
            if self._stop.is_set():
                return
            try:
                q.list_anomaly_events(self.handle, window)
            except Exception as exc:  # noqa: BLE001 - a warm-up never breaks the pass
                self._log(f"  [serve] warm-up: incidents {window}: {type(exc).__name__}: {exc}")
        for name in moved[:WARM_CHARTS_MAX]:
            for window in chart_windows:
                if self._stop.is_set():
                    return
                try:
                    q.metric_report_payload(self.handle, name, window, events=False)
                except Exception:  # noqa: BLE001 - that chart computes on demand instead
                    pass
            self._warmed[name] = stamps.get(name)

    def _work(self, board: _Board, activity: dict[str, Any], now: float) -> list[str]:
        """The metrics to (re)build, cold ones first."""
        cold: list[str] = []
        stale: list[str] = []
        with self._lock:
            for name in sorted(self.handle.metric_names):
                entry = board.entries.get(name)
                if entry is None:
                    cold.append(name)
                elif entry.key != self._key(name, activity) or (
                    now - entry.built_at > MAX_AGE_SECONDS
                ):
                    stale.append(name)
        return cold + stale

    def _key(self, name: str, activity: dict[str, Any]) -> tuple[str, str]:
        last = activity.get(name)
        return (str(last) if last is not None else "", _fingerprint(self.handle, name))

    def _rebuild(self, board: _Board, name: str, activity: dict[str, Any]) -> int:
        key = self._key(name, activity)
        row: dict[str, Any] | None = None
        error: str | None = None
        try:
            row = q.get_metric_status(self.handle, name, board.window, shared=False)
        except NotReadyError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 - one metric's failure is that row's error
            error = str(exc) or type(exc).__name__
        digest = _digest(row if error is None else {"error": error})
        with self._lock:
            if self._boards.get(board.window) is not board:
                return 0  # the window was dropped meanwhile
            old = board.entries.get(name)
            if old is not None and old.digest == digest:
                old.key, old.built_at = key, self._clock()
                return 0
            board.seq += 1
            board.entries[name] = _Entry(key, self._clock(), board.seq, digest, row, error)
            return 1

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._loop, name=f"dtk-serve-overview-{self.handle.name}", daemon=True
        )
        self._thread.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.refresh_once()
            except Exception as exc:  # noqa: BLE001 - the loop must outlive one bad pass
                self._log(f"  [serve] overview: refresh failed: {type(exc).__name__}: {exc}")
            self._wake.wait(self.refresh_seconds)


class OverviewCache:
    """Every served project's :class:`ProjectOverview`."""

    def __init__(
        self,
        registry: ProjectRegistry,
        *,
        refresh_seconds: float,
        log: Callable[[str], None] | None = None,
        warm_windows: tuple[str, ...] = (WARM_WINDOW,),
        idle_seconds: float = IDLE_SECONDS,
        max_windows: int = MAX_WINDOWS,
    ) -> None:
        self._log = log or (lambda _line: None)
        self._projects = {
            h.name: ProjectOverview(
                h,
                refresh_seconds=refresh_seconds,
                log=self._log,
                warm_windows=warm_windows,
                idle_seconds=idle_seconds,
                max_windows=max_windows,
            )
            for h in registry.handles
        }

    def project(self, name: str) -> ProjectOverview:
        return self._projects[name]

    def start(self) -> None:
        for p in self._projects.values():
            p.start()

    def shutdown(self) -> None:
        for p in self._projects.values():
            p.shutdown()

"""control/memo.py: reads shared by every viewer until the pipeline writes again."""

from __future__ import annotations

import threading
import time

from detectkit.control.memo import MAX_AGE_SECONDS, ReadMemo


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_an_answer_is_shared_until_its_metric_moves() -> None:
    clock = _Clock()
    memo = ReadMemo(clock)
    calls: list[int] = []

    def compute() -> int:
        calls.append(1)
        return len(calls)

    stamps = {"orders": "t1", "visits": "t1"}
    assert memo.get(("chart", "orders"), stamps, ["orders"], compute) == 1
    assert memo.get(("chart", "orders"), stamps, ["orders"], compute) == 1  # shared
    # another metric moved: this answer still holds
    assert memo.get(("chart", "orders"), {**stamps, "visits": "t2"}, ["orders"], compute) == 1
    # its own metric moved: recomputed once
    assert memo.get(("chart", "orders"), {**stamps, "orders": "t2"}, ["orders"], compute) == 2
    assert len(calls) == 2


def test_a_project_wide_answer_moves_with_any_metric() -> None:
    memo = ReadMemo(_Clock())
    calls: list[int] = []
    compute = lambda: calls.append(1) or len(calls)  # noqa: E731
    memo.get("events", {"a": "1", "b": "1"}, None, compute)
    memo.get("events", {"a": "1", "b": "1"}, None, compute)
    memo.get("events", {"a": "1", "b": "2"}, None, compute)
    assert len(calls) == 2


def test_no_version_means_no_caching() -> None:
    memo = ReadMemo(_Clock())
    calls: list[int] = []
    compute = lambda: calls.append(1) or len(calls)  # noqa: E731
    memo.get("events", {}, None, compute)
    memo.get("events", {}, None, compute)
    memo.get("chart", {"other": "1"}, ["orders"], compute)  # never run: no stamp
    memo.get("chart", {"other": "1"}, ["orders"], compute)
    assert len(calls) == 4


def test_an_answer_ages_out_even_without_a_run() -> None:
    clock = _Clock()
    memo = ReadMemo(clock)
    calls: list[int] = []
    compute = lambda: calls.append(1) or len(calls)  # noqa: E731
    memo.get("k", {"m": "1"}, ["m"], compute)
    clock.t += MAX_AGE_SECONDS - 1
    memo.get("k", {"m": "1"}, ["m"], compute)
    clock.t += 2
    memo.get("k", {"m": "1"}, ["m"], compute)
    assert len(calls) == 2


def test_two_viewers_at_once_compute_once() -> None:
    memo = ReadMemo()
    calls: list[int] = []
    gate = threading.Event()

    def compute() -> int:
        calls.append(1)
        gate.wait(2)
        return 7

    out: list[int] = []
    threads = [
        threading.Thread(target=lambda: out.append(memo.get("k", {"m": "1"}, ["m"], compute)))
        for _ in range(4)
    ]
    for t in threads:
        t.start()
    time.sleep(0.1)
    gate.set()
    for t in threads:
        t.join()
    assert out == [7, 7, 7, 7] and len(calls) == 1


def test_stamps_are_reread_at_most_every_15_seconds() -> None:
    clock = _Clock()
    memo = ReadMemo(clock)
    reads: list[int] = []

    def read() -> dict[str, str]:
        reads.append(1)
        return {"m": str(len(reads))}

    assert memo.activity(read) == {"m": "1"}
    clock.t += 10
    assert memo.activity(read) == {"m": "1"}
    clock.t += 6
    assert memo.activity(read) == {"m": "2"}
    memo.forget_activity()
    assert memo.activity(read) == {"m": "3"}
    memo.set_activity({"m": "x"})
    assert memo.activity(read) == {"m": "x"}
    assert memo.activity(lambda: 1 / 0) == {"m": "x"}  # still fresh
    clock.t += 20
    assert memo.activity(lambda: 1 / 0) == {}  # a failed read: unknown


def test_page_chart_window_spells_windows_like_the_page() -> None:
    from detectkit.serve.overview_cache import page_chart_window

    assert [page_chart_window(w) for w in ("24h", "7d", "14d", "30d", "90d", "all")] == [
        "3d",
        "3w",
        "6w",
        "90d",
        "270d",
        None,
    ]

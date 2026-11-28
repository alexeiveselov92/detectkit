"""The ``dtk`` command lines an action spawns.

Actions never run the pipeline in-process: each one starts the real CLI as a
subprocess (tracked by :class:`~detectkit.control.jobs.JobManager`), exactly as
if typed at a terminal, so the spawned command takes its own pipeline lock.
These builders are module-level so tests can monkeypatch them with trivial
one-liners.
"""

from __future__ import annotations

import os
import sys


def subprocess_env() -> dict[str, str]:
    """The spawned command's environment: ours, minus the hosted platform's own secrets.

    ``DTK_SERVE_*`` (the gateway bearer, the role lists) configure ``dtk serve``
    itself; a spawned ``dtk run`` never needs them, so they don't leak into it.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("DTK_SERVE_")}
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _dtk(*args: str) -> list[str]:
    return [sys.executable, "-m", "detectkit.cli.main", *args]


def pipeline_argv(
    *,
    select: str,
    steps: list[str],
    from_date: str | None,
    to_date: str | None,
    full_refresh: bool,
    force: bool,
    profile: str | None,
) -> list[str]:
    """``dtk run`` argv for the given options."""
    argv = _dtk("run", "--select", select, "--steps", ",".join(steps))
    if from_date:
        argv += ["--from", from_date]
    if to_date:
        argv += ["--to", to_date]
    if full_refresh:
        argv.append("--full-refresh")
    if force:
        argv.append("--force")
    if profile:
        argv += ["--profile", profile]
    return argv


def autotune_argv(
    *, select: str, from_date: str | None, to_date: str | None, profile: str | None
) -> list[str]:
    """``dtk autotune`` argv."""
    argv = _dtk("autotune", "--select", select)
    if from_date:
        argv += ["--from", from_date]
    if to_date:
        argv += ["--to", to_date]
    if profile:
        argv += ["--profile", profile]
    return argv


def unlock_argv(*, select: str, profile: str | None) -> list[str]:
    """``dtk unlock`` argv."""
    argv = _dtk("unlock", "--select", select)
    if profile:
        argv += ["--profile", profile]
    return argv


def clean_argv(*, select: str, profile: str | None) -> list[str]:
    """``dtk clean --select … --execute`` argv."""
    argv = _dtk("clean", "--select", select, "--execute")
    if profile:
        argv += ["--profile", profile]
    return argv


def tune_argv(*, metric: str, profile: str | None) -> list[str]:
    """``dtk tune`` argv (server mode, no browser)."""
    argv = _dtk("tune", "--select", metric, "--no-open")
    if profile:
        argv += ["--profile", profile]
    return argv


def advise_argv(
    *,
    metric: str,
    from_date: str | None,
    to_date: str | None,
    scoring: str | None,
    labels_path: str | None,
    profile: str | None,
) -> list[str]:
    """The advisory autotune job (:mod:`detectkit.control.advise`) — persists nothing."""
    argv = [sys.executable, "-m", "detectkit.control.advise", "--metric", metric]
    if from_date:
        argv += ["--from", from_date]
    if to_date:
        argv += ["--to", to_date]
    if scoring:
        argv += ["--scoring", scoring]
    if labels_path:
        argv += ["--labels", labels_path, "--delete-labels"]
    if profile:
        argv += ["--profile", profile]
    return argv

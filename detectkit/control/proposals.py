"""Config changes as proposals: validate, plan, hand to a store.

Metric YAML is the source of truth, and in production the YAML that runs is the
YAML on the project repository's default branch. So a hosted platform doesn't
edit its own copy: every change is **validated** here (the full ``MetricConfig``
plus a deep detector-params check, the same as ``dtk ui``'s editor), **planned**
against the store's current text (optimistic concurrency through the
``digest`` the actor read), and **submitted** to a :class:`ConfigStore`:

- ``local`` — :class:`LocalStore` writes in place through the existing
  metric-file actions (archive to ``metrics/.history/`` first), like ``dtk ui``.
  For a single-box installation whose working copy is what runs.
- ``pr`` — a pull request on the project repository, opened by a bot naming the
  actor (``detectkit.serve.forge.GitHubStore``). Nothing is live until a person
  merges.

Paths are **project-relative POSIX paths** (``metrics/orders.yml``); a store maps
them onto its own location.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Protocol

from detectkit.control import actions
from detectkit.control.actor import Actor
from detectkit.control.errors import ConflictError, InvalidRequestError, NotFoundError
from detectkit.control.jobs import JobManager
from detectkit.control.metric_files import (
    ensure_unique_name,
    parse_metric_text,
    planned_create_path,
    text_digest,
)
from detectkit.control.project import ProjectHandle

ChangeKind = Literal["update", "create", "delete", "add_file"]


@dataclass(frozen=True)
class ConfigChange:
    """One validated, planned change to one metric file."""

    kind: ChangeKind  # add_file: a new non-metric file (an incident-labels version)
    metric: str
    path: str  # project-relative POSIX path
    text: str | None  # the new content; None for a delete
    base_digest: str | None  # text_digest of the content the change was planned against
    summary: str


class ConfigStore(Protocol):
    """Where metric YAML lives, and how a change lands there."""

    mode: str

    def read(self, project: ProjectHandle, path: str) -> str | None:
        """The current text of *path* in the source of truth, or ``None``."""

    def submit(self, project: ProjectHandle, change: ConfigChange, actor: Actor) -> dict[str, Any]:
        """Apply or propose *change*; return what happened (a PR link, a written file)."""


def _normalized(text: str) -> str:
    return text if text.endswith("\n") else text + "\n"


def metric_rel_path(project: ProjectHandle, metric: str) -> str:
    """The project-relative POSIX path of an in-scope metric's file."""
    path, _config = project.require_metric(metric)
    absolute = project.abs_path(path)
    try:
        return absolute.resolve().relative_to(project.project_root.resolve()).as_posix()
    except ValueError as exc:
        raise InvalidRequestError(f"metric {metric!r} lives outside its project: {path}") from exc


def _validate(text: Any) -> tuple[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise InvalidRequestError("'yaml' must be a non-empty string (the whole metric YAML)")
    try:
        return _normalized(text), parse_metric_text(text)
    except ValueError as exc:
        raise InvalidRequestError(str(exc)) from exc


def get_metric_source(project: ProjectHandle, store: ConfigStore, metric: str) -> dict[str, Any]:
    """The metric's YAML as the store holds it now, plus the digest a change must echo."""
    path = metric_rel_path(project, metric)
    text = store.read(project, path)
    if text is None:
        raise NotFoundError(
            f"{path} is not in the {_source_name(store)} (it may have been removed there)"
        )
    return {
        "metric": metric,
        "path": path,
        "source": _source_name(store),
        "text": text,
        "digest": text_digest(text),
    }


def _source_name(store: ConfigStore) -> str:
    return "default branch" if store.mode == "pr" else "project directory"


def _check_digest(current: str, digest: Any, path: str, store: ConfigStore) -> None:
    if not isinstance(digest, str) or not digest:
        raise InvalidRequestError(
            "'base_digest' is required: read the metric with get_metric_source first and "
            "pass its digest, so a change can't silently overwrite a newer version"
        )
    if text_digest(current) != digest:
        raise ConflictError(
            f"{path} changed in the {_source_name(store)} since it was read; nothing was "
            "proposed — read it again with get_metric_source and redo the change"
        )


def plan_update(
    project: ProjectHandle, store: ConfigStore, metric: str, text: Any, base_digest: Any
) -> ConfigChange:
    path = metric_rel_path(project, metric)
    body, config = _validate(text)
    current = store.read(project, path)
    if current is None:
        raise NotFoundError(f"{path} is not in the {_source_name(store)}")
    _check_digest(current, base_digest, path, store)
    if text_digest(_normalized(current)) == text_digest(body):
        raise InvalidRequestError("the proposed YAML is identical to the current one")
    if config.name != metric:
        try:
            ensure_unique_name(
                project.project_root, config.name, exclude=project.abs_path(Path(path))
            )
        except ValueError as exc:
            raise InvalidRequestError(str(exc)) from exc
    summary = (
        f"update metric {metric}"
        if config.name == metric
        else f"update metric {metric} (renamed to {config.name})"
    )
    return ConfigChange("update", metric, path, body, text_digest(current), summary)


def plan_create(
    project: ProjectHandle, store: ConfigStore, text: Any, folder: Any = ""
) -> ConfigChange:
    body, config = _validate(text)
    if folder is None:
        folder = ""
    if not isinstance(folder, str):
        raise InvalidRequestError("'folder' must be a string")
    try:
        target = planned_create_path(
            project_root=project.project_root, config=config, folder=folder
        )
        ensure_unique_name(project.project_root, config.name)
    except ValueError as exc:
        raise InvalidRequestError(str(exc)) from exc
    path = target.relative_to(project.project_root).as_posix()
    if store.read(project, path) is not None:
        raise ConflictError(f"{path} already exists in the {_source_name(store)}")
    return ConfigChange("create", config.name, path, body, None, f"create metric {config.name}")


def plan_delete(project: ProjectHandle, store: ConfigStore, metric: str) -> ConfigChange:
    path = metric_rel_path(project, metric)
    current = store.read(project, path)
    if current is None:
        raise NotFoundError(f"{path} is not in the {_source_name(store)}")
    return ConfigChange(
        "delete", metric, path, None, text_digest(current), f"delete metric {metric}"
    )


def plan_suppress(
    project: ProjectHandle, store: ConfigStore, metric: str, until: Any, base_digest: Any = None
) -> tuple[ConfigChange, bool]:
    """Set ``suppress_until`` on every alerting block of *metric*.

    Returns ``(change, kept_layout)``: the file is edited in place where its shape
    allows (comments kept, a one-line-per-block diff), else re-emitted. While the
    deadline is in the future the alert step skips the metric entirely
    (load/detect keep running). *base_digest*, when given, must match.
    """
    from detectkit.config.metric_config import parse_suppress_until  # noqa: PLC0415
    from detectkit.control.yaml_patch import set_suppress_until  # noqa: PLC0415

    if not isinstance(until, str) or not until.strip():
        raise InvalidRequestError("'until' must be a UTC datetime like '2026-04-11 18:00:00'")
    try:
        parse_suppress_until(until)
    except ValueError as exc:
        raise InvalidRequestError(str(exc)) from exc
    path = metric_rel_path(project, metric)
    current = store.read(project, path)
    if current is None:
        raise NotFoundError(f"{path} is not in the {_source_name(store)}")
    if base_digest is not None:
        _check_digest(current, base_digest, path, store)
    try:
        text, kept = set_suppress_until(current, until.strip())
    except ValueError as exc:
        raise InvalidRequestError(f"{metric}: {exc}") from exc
    body, _config = _validate(text)
    summary = f"suppress alerts for {metric} until {until.strip()} UTC"
    return ConfigChange("update", metric, path, body, text_digest(current), summary), kept


def plan_labels(
    project: ProjectHandle, store: ConfigStore, metric: str, text: Any, name: Any = ""
) -> ConfigChange:
    """A new versioned ``incidents/<metric>/<metric>[-<name>]-<stamp>.yml`` labels file.

    Validated against the canonical labels schema (the one ``dtk tune``'s Label mode
    writes and ``dtk autotune`` reads); a ``metric:`` declared in the file must match.
    Labels are versioned, never overwritten: the newest file is what autotune reads.
    """
    from detectkit.autotune.labels import parse_incident_labels, versioned_labels_path  # noqa

    _path, config = project.require_metric(metric)
    if not isinstance(text, str) or not text.strip():
        raise InvalidRequestError("'labels_yaml' must be a non-empty string")
    if name is not None and not isinstance(name, str):
        raise InvalidRequestError("'name' must be a string")
    try:
        import yaml  # noqa: PLC0415

        parsed = parse_incident_labels(
            yaml.safe_load(text),
            interval_seconds=config.get_interval().seconds,
            metric_name=metric,
        )
    except Exception as exc:  # noqa: BLE001 - every schema failure is the caller's input
        raise InvalidRequestError(f"invalid incident labels: {exc}") from exc
    if not parsed.intervals and not parsed.points:
        raise InvalidRequestError("the labels contain no incidents")
    target = versioned_labels_path(Path("incidents") / metric, metric, name or "")
    path = target.as_posix()
    if store.read(project, path) is not None:
        raise ConflictError(f"{path} already exists; retry in a second")
    count = len(parsed.intervals) + len(parsed.points)
    return ConfigChange(
        "add_file", metric, path, _normalized(text), None, f"label {count} incident(s) for {metric}"
    )


def plan_tuned(
    project: ProjectHandle,
    store: ConfigStore,
    metric: str,
    detectors: list[Any],
    *,
    consecutive_anomalies: int | None = None,
    anomaly_window_update: tuple[str | None, float | None] | None = None,
    summary: str,
    what: str = "the tuned config",
) -> ConfigChange:
    """The metric's YAML with tuned detectors (``TunedDetector``) merged in.

    The pure half of the ``dtk tune`` Apply (``merge_tuned_config``): each tuned
    detector replaces its own slot, every other detector is kept verbatim, and the
    alert rule lands on the first alerting block. Merged against the store's
    **current** text, so the change carries that text's digest. The file is
    re-emitted, so hand-written comments don't survive (the pull request's diff
    shows it all).
    """
    from detectkit.control.yaml_patch import block_dump  # noqa: PLC0415
    from detectkit.tuning.config_writer import merge_tuned_config  # noqa: PLC0415

    path = metric_rel_path(project, metric)
    current = store.read(project, path)
    if current is None:
        raise NotFoundError(f"{path} is not in the {_source_name(store)}")
    try:
        merged = merge_tuned_config(
            current,
            detectors=detectors,
            consecutive_anomalies=consecutive_anomalies,
            anomaly_window_update=anomaly_window_update,
            source=path,
        )
    except ValueError as exc:
        raise InvalidRequestError(f"{what} doesn't apply to {path}: {exc}") from exc
    body, _config = _validate(block_dump(merged.raw))
    if text_digest(_normalized(current)) == text_digest(body):
        raise InvalidRequestError(f"{what} matches the current config")
    return ConfigChange("update", metric, path, body, text_digest(current), summary)


def plan_autotune(
    project: ProjectHandle, store: ConfigStore, metric: str, result: Any
) -> ConfigChange:
    """The metric's YAML with an advisory autotune winner merged in.

    *result* is an advisory autotune job's result (``detectkit.control.advise``).
    The winner replaces the detector the job tuned (``detector_index``, as the
    ``dtk tune`` Apply does); the fraction pair lands only when the search adopted
    it. See :func:`plan_tuned`.
    """
    from detectkit.tuning.config_writer import TunedDetector  # noqa: PLC0415

    if not isinstance(result, dict) or not isinstance(result.get("detector"), dict):
        raise InvalidRequestError("not an advisory autotune result")
    if result.get("metric") != metric:
        raise InvalidRequestError(f"the result is for {result.get('metric')!r}, not {metric!r}")
    det = result["detector"]
    index = result.get("detector_index")
    window, share = result.get("anomaly_window"), result.get("min_anomaly_share")
    params = det.get("params") or {}
    knobs = ", ".join(
        f"{k}={params[k]}" for k in ("threshold", "window_size", "lags") if k in params
    )
    return plan_tuned(
        project,
        store,
        metric,
        [
            TunedDetector(
                type=str(det.get("type", "")),
                params=dict(params),
                index=index if isinstance(index, int) else None,
            )
        ],
        consecutive_anomalies=result.get("consecutive_anomalies"),
        anomaly_window_update=(window, share) if window and share else None,
        summary=f"apply autotune to {metric}: {det.get('type')}" + (f" ({knobs})" if knobs else ""),
        what="the autotune winner",
    )


class LocalStore:
    """``local`` mode: write in place through the metric-file actions (with archive)."""

    mode = "local"

    def __init__(self, jobs_for: Any) -> None:
        # jobs_for(project) -> JobManager: the tuner guard needs the project's jobs
        self._jobs_for = jobs_for

    def read(self, project: ProjectHandle, path: str) -> str | None:
        target = project.project_root / PurePosixPath(path)
        try:
            return target.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def submit(self, project: ProjectHandle, change: ConfigChange, actor: Actor) -> dict[str, Any]:
        jobs: JobManager = self._jobs_for(project)
        if change.kind == "add_file":
            target = project.project_root / PurePosixPath(change.path)
            if target.exists():
                raise ConflictError(f"{change.path} already exists")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(change.text or "", encoding="utf-8")
            return {
                "mode": "local",
                "applied": True,
                "summary": change.summary,
                "file": str(target),
            }
        if change.kind == "create":
            folder = str(PurePosixPath(change.path).parent.relative_to("metrics"))
            result = actions.create_metric(
                project, actor, text=change.text, folder="" if folder == "." else folder
            )
        elif change.kind == "update":
            result = actions.update_metric(
                project, jobs, actor, change.metric, text=change.text, digest=change.base_digest
            )
        else:
            result = actions.delete_metric(
                project, jobs, actor, change.metric, confirm=change.metric
            )
        return {"mode": "local", "applied": True, "summary": change.summary, **result}

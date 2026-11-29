"""Advisory autotune as a job: compute the winner, persist nothing.

``python -m detectkit.control.advise --metric <name> …`` is what an advisory
autotune job runs. It is the computation ``dtk tune``'s **Autotune** mode does
server-side — the shared :func:`~detectkit.autotune.runner.autotune_from_data`
engine over the metric's already-loaded ``_dtk_datapoints`` — but as its own
process, so a long search never holds the server's interpreter (the engine is
CPU-bound Python) and the job can be stopped like any other.

It opens the project **read-only** (:func:`~detectkit.control.project.load_project`:
no DDL, no ``ensure_tables``), takes no pipeline lock, and writes nothing: no
``_dtk_autotune_runs`` row, no ``__tuned_<id>.yml``, no detections. Its stdout is
the same stage log ``dtk autotune`` prints, followed by one
:data:`~detectkit.control.jobs.RESULT_PREFIX` line carrying the winner as JSON,
which the job registry keeps as the job's ``result``. Turning that result into a
config change is the caller's step (a proposal), never this module's.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from detectkit.control.jobs import RESULT_PREFIX


def _json_default(o: Any) -> Any:
    import numpy as np

    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m detectkit.control.advise")
    p.add_argument("--metric", required=True)
    p.add_argument("--project-dir", default=".")
    p.add_argument("--from", dest="from_date")
    p.add_argument("--to", dest="to_date")
    p.add_argument("--profile")
    p.add_argument("--scoring")
    p.add_argument("--labels", help="a labels file to use instead of the metric's own")
    p.add_argument(
        "--delete-labels", action="store_true", help="remove the --labels file once read"
    )
    return p


def _labels(
    args: argparse.Namespace, metric: str, interval_seconds: int, root: Path, cfg: Any
) -> tuple[Any, str]:
    from detectkit.autotune.labels import parse_labels_file
    from detectkit.cli.commands.autotune import _resolve_labels

    if args.labels:
        path = Path(args.labels)
        try:
            labels = parse_labels_file(path, interval_seconds=interval_seconds, metric_name=metric)
        finally:
            if args.delete_labels:
                path.unlink(missing_ok=True)
        return labels, "labels passed with the request"
    # Same precedence as `dtk autotune` (config labels_file > inline > the newest
    # incidents/<metric>/ file > none); stdin is not a terminal, so it never prompts.
    return _resolve_labels(
        metric_name=metric,
        interval_seconds=interval_seconds,
        incidents_path=None,
        autotune_cfg=cfg,
        project_root=root,
    )


def advise(args: argparse.Namespace) -> dict[str, Any]:
    """Run the engine for one metric; return the JSON-safe result. Raises on any problem."""
    import click

    from detectkit.autotune.runner import autotune_from_data
    from detectkit.cli._output import AUTOTUNE_STAGE_TITLES, StageLogRenderer
    from detectkit.cli.commands.autotune import alert_direction
    from detectkit.cli.commands.run import parse_date
    from detectkit.config.metric_config import AutoTuneConfig
    from detectkit.control.project import load_project
    from detectkit.tuning.payload import _choose_seed_index

    root = Path(args.project_dir).resolve()
    handle = load_project(project_root=root, selector=args.metric, profile=args.profile)
    _path, config = handle.require_metric(args.metric)
    autotune_cfg = config.autotune or AutoTuneConfig()
    if not autotune_cfg.enabled:
        raise ValueError("autotune is disabled in this metric's config (autotune.enabled: false)")
    interval_seconds = config.get_interval().seconds

    from_dt = parse_date(args.from_date) if args.from_date else None
    to_dt = parse_date(args.to_date) if args.to_date else None
    internal = handle.require_internal()
    data = internal.load_datapoints(args.metric, from_timestamp=from_dt, to_timestamp=to_dt)
    if len(data["timestamp"]) == 0:
        raise ValueError(
            f"no datapoints for {args.metric} in that window — run the load step first "
            "(run_pipeline with steps load,detect)"
        )
    labels, label_source = _labels(args, args.metric, interval_seconds, root, autotune_cfg)
    click.echo(click.style(f"Advisory autotune: {args.metric}", fg="cyan", bold=True))
    click.echo(f"  Datapoints: {len(data['timestamp']):,} (interval {interval_seconds}s)")
    click.echo(f"  Labels: {label_source}")
    click.echo("  Advisory: nothing is persisted; the result is a proposal to review.")

    result = autotune_from_data(
        metric_name=args.metric,
        data=data,
        labels=labels,
        interval_seconds=interval_seconds,
        autotune_cfg=autotune_cfg,
        scoring_override=args.scoring,
        on_stage=StageLogRenderer(titles=AUTOTUNE_STAGE_TITLES, echo=click.echo),
        direction=alert_direction(config),
    )
    params = dict(result.chosen_detector_params)
    click.echo(
        click.style("  ✓ Winner: ", fg="green")
        + f"{result.chosen_detector_type} {json.dumps(params, default=_json_default)}"
        + f" (score {result.score:.4f})"
    )
    return {
        "metric": args.metric,
        "detector": {"type": result.chosen_detector_type, "params": params},
        # the configured detector the winner replaces (the one the tune cockpit
        # opens on: the first windowed, else the first tunable; None appends)
        "detector_index": _choose_seed_index(config),
        "consecutive_anomalies": result.consecutive_anomalies,
        "anomaly_window": result.anomaly_window,
        "min_anomaly_share": result.min_anomaly_share,
        "seasonality": result.chosen_seasonality,
        "score": result.score,
        "scoring_metric": result.scoring_metric,
        "mode": result.mode,
        "n_points": result.n_points,
        "training_start": (
            result.training_start.strftime("%Y-%m-%d %H:%M:%S") if result.training_start else None
        ),
        "training_end": (
            result.training_end.strftime("%Y-%m-%d %H:%M:%S") if result.training_end else None
        ),
        "n_candidates": len(result.candidate_detector_ids),
        "labels_source": label_source,
        "labels_summary": result.labels_summary,
        "cv_per_fold": result.cv_per_fold,
        "decision_log": result.decision_log,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = advise(args)
    except Exception as exc:  # noqa: BLE001 - the job's log tail explains; exit 1 marks it failed
        print(f"  ✗ advisory autotune failed: {exc}", flush=True)
        return 1
    print(RESULT_PREFIX + json.dumps(result, default=_json_default, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

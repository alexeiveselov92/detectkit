"""Implementation of ``dtk correlate``: learn co-anomaly links (RFC 0002 phase 3a).

Reads the stored detections of every enabled metric over ``--window``, learns which
metrics tend to break together although nothing structural ties them
(:mod:`detectkit.control.links`), and **replaces** ``_dtk_metric_links`` with the
result, so a link that stopped holding disappears. Advisory, like ``dtk autotune``:
it never touches detectors, alerts or the pipeline's tables, and takes no pipeline
lock. Links group anomaly events only under ``correlation.learned_links: true``.

Exit code 0 on success, 1 on a failure (project / database / nothing stored in the
window), 2 on a usage error.
"""

from __future__ import annotations

import json
import threading
from typing import Any

import click

WINDOWS = ("7d", "30d", "90d", "all")


def _fmt_lag(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    sign = "-" if seconds < 0 else "+"
    s = abs(int(seconds))
    if s >= 3600:
        return f"{sign}{s / 3600:.1f}h"
    return f"{sign}{s // 60}min"


def _link_json(link: Any) -> dict[str, Any]:
    return {"metric": link.metric, "linked_metric": link.linked_metric, **link.evidence()}


def run_correlate(*, window: str, profile: str | None, dry_run: bool, as_json: bool) -> int:
    from detectkit.cli.commands.run import find_project_root, select_metrics  # noqa: PLC0415
    from detectkit.config.profile import ProfilesConfig  # noqa: PLC0415
    from detectkit.config.project_config import ProjectConfig  # noqa: PLC0415
    from detectkit.control.project import ProjectHandle  # noqa: PLC0415
    from detectkit.control.queries import learn_project_links  # noqa: PLC0415
    from detectkit.database.internal_tables import InternalTablesManager  # noqa: PLC0415

    def say(text: str) -> None:
        click.echo(text, err=as_json)

    def fail(text: str) -> int:
        click.echo(click.style(f"Error: {text}", fg="red", bold=True), err=True)
        return 1

    if window not in WINDOWS:
        click.echo(
            f"Error: invalid --window {window!r}. Choose one of: {', '.join(WINDOWS)}.", err=True
        )
        return 2
    root = find_project_root()
    if not root:
        click.echo("Error: Not in a detectkit project directory!", err=True)
        return 2
    try:
        project_config = ProjectConfig.from_yaml_file(root / "detectkit_project.yml")
        selected = select_metrics("*", root)
    except Exception as exc:  # noqa: BLE001 - reported, exit 1
        return fail(f"loading the project: {exc}")
    profiles_path = root / "profiles.yml"
    if not profiles_path.exists():
        return fail(f"profiles.yml not found (expected at {profiles_path})")
    try:
        profiles_config = ProfilesConfig.from_yaml(profiles_path)
        internal = InternalTablesManager(profiles_config.create_manager(profile))
        internal.ensure_tables()
    except Exception as exc:  # noqa: BLE001
        return fail(f"connecting to the database: {exc}")

    handle = ProjectHandle(
        project_root=root,
        project_config=project_config,
        profiles_config=profiles_config,
        internal=internal,
        profile_name=profile,
        selector="*",
        metrics_by_name={config.name: (path, config) for path, config in selected},
        tables_ready=True,
        lock=threading.Lock(),
    )
    say(click.style(f"dtk correlate: {project_config.name}", fg="cyan", bold=True))
    say(f"  learning co-anomaly links over {window} ({len(selected)} metric(s))")
    try:
        result = learn_project_links(handle, window)
    except Exception as exc:  # noqa: BLE001
        return fail(f"learning links: {exc}")
    links = result["links"]
    if result["metrics_scanned"] == 0:
        return fail(f"no stored datapoints in the {window} window: nothing to learn from")

    written = False
    if not dry_run:
        try:
            internal.ensure_links_table()
            internal.replace_metric_links(links)
            written = True
        except Exception as exc:  # noqa: BLE001
            return fail(f"writing _dtk_metric_links: {exc}")

    if as_json:
        click.echo(
            json.dumps(
                {
                    "schema_version": 1,
                    "project": project_config.name,
                    "window": window,
                    "metrics_scanned": result["metrics_scanned"],
                    "learned_links_enabled": project_config.correlation.learned_links,
                    "written": written,
                    "links": [_link_json(link) for link in links],
                },
                indent=2,
            )
        )
        return 0

    say(f"  {result['metrics_scanned']} metric(s) with data, {len(links)} link(s) kept\n")
    for link in links:
        say(
            f"  {link.metric} → {link.linked_metric}: "
            f"{link.co_episodes}/{link.episodes} episodes "
            f"({link.share:.0%}), lift {link.lift:.1f}×, p {link.p_value:.3f}, "
            f"lag {_fmt_lag(link.lag_seconds)}"
        )
    if not links:
        say("  no metric pair breaks together more often than chance")
    say("")
    if dry_run:
        say("Dry run: _dtk_metric_links left unchanged.")
    else:
        say(f"Wrote {len(links)} link(s) to _dtk_metric_links (the previous set replaced).")
    if not project_config.correlation.learned_links:
        say(
            "Links are advisory: get_related_metrics shows them. Set "
            "`correlation: {learned_links: true}` to let them join anomaly events."
        )
    return 0

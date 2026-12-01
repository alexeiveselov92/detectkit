"""Implementation of ``dtk lineage``: the project's metric families, validated (RFC 0002).

Reads every metric under ``metrics/`` (never a subset: lineage is a property of the
whole pool), prints each family — a measure, its total and slices, the ratios built
on it — plus the metrics that declare nothing, and checks the lineage the same way
project load does. Exit code 0 when valid, 1 on an error (a duplicate definition, two
spellings of one slice key, a missing block under ``lineage: required``), 2 when not
in a project. An onboarding pipeline gates on it before merging generated metrics.
"""

from __future__ import annotations

import json
from typing import Any

import click

from detectkit.config.lineage import build_families, lineage_report, lineage_required


def _slice_text(sl: dict[str, str]) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(sl.items())) or "total"


def run_lineage(*, as_json: bool) -> int:
    from detectkit.cli.commands.run import find_project_root  # noqa: PLC0415
    from detectkit.config.validator import (  # noqa: PLC0415
        discover_metric_files,
        validate_metric_uniqueness,
    )

    root = find_project_root()
    if not root:
        click.echo("Error: Not in a detectkit project directory!", err=True)
        return 2
    metrics_dir = root / "metrics"
    try:
        pairs = validate_metric_uniqueness(
            discover_metric_files(metrics_dir) if metrics_dir.exists() else []
        )
    except ValueError as exc:
        click.echo(click.style(f"Error: {exc}", fg="red", bold=True), err=True)
        return 1
    required = lineage_required(root)
    report = lineage_report(pairs, required=required)
    families = build_families(config for _p, config in pairs)
    undeclared = sorted(config.name for _p, config in pairs if config.lineage is None)

    if as_json:
        payload: dict[str, Any] = {
            "lineage": "required" if required else "optional",
            "metrics": len(pairs),
            "families": [
                {
                    "measure": fam.measure,
                    "members": [
                        {"metric": name, "slice": sl}
                        for name, sl in sorted(fam.members.items(), key=lambda kv: len(kv[1]))
                    ],
                    "ratios": [{"metric": n, "role": r} for n, r in sorted(fam.ratios.items())],
                }
                for fam in families.values()
            ],
            "undeclared": undeclared,
            "errors": report.errors,
            "warnings": report.warnings,
        }
        click.echo(json.dumps(payload, indent=2))
        return 1 if report.errors else 0

    click.echo(
        f"Project root: {root}\n{len(pairs)} metric(s), lineage "
        f"{'required' if required else 'optional'}\n"
    )
    for fam in families.values():
        click.echo(click.style(f"measure {fam.measure}", bold=True))
        for name, sl in sorted(fam.members.items(), key=lambda kv: (len(kv[1]), kv[0])):
            indent = "  " * (1 + len(sl))
            click.echo(f"{indent}{name}  [{_slice_text(sl)}]")
        for name, role in sorted(fam.ratios.items()):
            click.echo(f"  {name}  [ratio, {role}]")
    if undeclared:
        click.echo(click.style(f"\nno lineage declared ({len(undeclared)}):", fg="yellow"))
        for name in undeclared:
            click.echo(f"  {name}")
    for warning in report.warnings:
        click.echo(click.style(f"\nwarning: {warning}", fg="yellow"))
    if report.errors:
        click.echo(click.style(f"\n{len(report.errors)} lineage error(s):", fg="red", bold=True))
        for error in report.errors:
            click.echo(click.style(f"  - {error}", fg="red"))
        return 1
    click.echo(click.style("\nlineage OK", fg="green"))
    return 0

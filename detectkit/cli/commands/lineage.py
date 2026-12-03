"""Implementation of ``dtk lineage``: the project's metric families, validated (RFC 0002).

Reads every metric under ``metrics/`` (never a subset: lineage is a property of the
whole pool), prints each family — a measure, its total and slices, the ratios built
on it — plus the metrics that declare nothing, and checks the lineage the same way
project load does. Exit code 0 when valid, 1 on an error (a duplicate definition, two
spellings of one slice key, a missing block under ``lineage: required``), 2 when not
in a project. An onboarding pipeline gates on it before merging generated metrics.

``dtk lineage check`` adds the "looks derived" lint (RFC 0002 phase 3b) over the
stored series: pairs with no lineage relation whose numbers look structural. Exit 1
when the static check fails or any pair is flagged — declare the lineage, or list
the pair under ``correlation.independent`` once you've confirmed it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import click

from detectkit.config.lineage import (
    LineageReport,
    build_families,
    lineage_report,
    lineage_required,
)

WINDOWS = ("7d", "30d", "90d", "all")


def _slice_text(sl: dict[str, str]) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(sl.items())) or "total"


def _load(root: Path) -> tuple[list[tuple[Path, Any]], LineageReport, bool] | None:
    """Every metric under ``metrics/``, the lineage report, and ``lineage: required``."""
    from detectkit.config.validator import (  # noqa: PLC0415
        discover_metric_files,
        validate_metric_uniqueness,
    )

    metrics_dir = root / "metrics"
    try:
        pairs = validate_metric_uniqueness(
            discover_metric_files(metrics_dir) if metrics_dir.exists() else []
        )
    except ValueError as exc:
        click.echo(click.style(f"Error: {exc}", fg="red", bold=True), err=True)
        return None
    required = lineage_required(root)
    return pairs, lineage_report(pairs, required=required), required


def run_lineage(*, as_json: bool) -> int:
    from detectkit.cli.commands.run import find_project_root  # noqa: PLC0415

    root = find_project_root()
    if not root:
        click.echo("Error: Not in a detectkit project directory!", err=True)
        return 2
    loaded = _load(root)
    if loaded is None:
        return 1
    pairs, report, required = loaded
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


def _pair_line(pair: Any) -> str:
    bits = []
    if pair.contained is not None and "contained" in pair.reasons:
        bits.append(
            f"{pair.smaller} <= {pair.larger} at {pair.contained:.1%} of points, "
            f"share {pair.share:.2f} \u00b1 {pair.share_spread:.0%}"
        )
    if pair.residual_corr is not None and "moves_together" in pair.reasons:
        bits.append(f"residual correlation {pair.residual_corr:.3f}")
    return f"  {pair.larger} \u2194 {pair.smaller}: " + "; ".join(bits)


def run_lineage_check(*, window: str, profile: str | None, as_json: bool) -> int:
    """``dtk lineage check``: the static lineage check plus the "looks derived" lint."""
    from detectkit.cli.commands.run import find_project_root  # noqa: PLC0415
    from detectkit.control.errors import ControlError  # noqa: PLC0415
    from detectkit.control.project import load_project  # noqa: PLC0415
    from detectkit.control.queries import lint_project_derived  # noqa: PLC0415

    def say(text: str) -> None:
        click.echo(text, err=as_json)

    if window not in WINDOWS:
        click.echo(
            f"Error: invalid --window {window!r}. Choose one of: {', '.join(WINDOWS)}.", err=True
        )
        return 2
    root = find_project_root()
    if not root:
        click.echo("Error: Not in a detectkit project directory!", err=True)
        return 2
    loaded = _load(root)
    if loaded is None:
        return 1
    pairs, report, required = loaded

    lint: dict[str, Any] = {"window": window}
    flagged: list[Any] = []
    try:
        handle = load_project(project_root=root, selector="*", profile=profile)
    except ControlError as exc:
        click.echo(click.style(f"Error: {exc}", fg="red", bold=True), err=True)
        return 1
    try:
        if handle.internal is None or not handle.tables_ready:
            lint.update(status="skipped", reason="no stored state yet (run `dtk run` first)")
        else:
            result = lint_project_derived(handle, window)
            flagged = result["pairs"]
            lint.update(
                status="ran",
                metrics_scanned=result["metrics_scanned"],
                pairs_compared=result["pairs_compared"],
                stale_confirmations=result["stale_confirmations"],
            )
    except Exception as exc:  # noqa: BLE001 - a database failure fails the gate
        click.echo(click.style(f"Error: the lint failed: {exc}", fg="red", bold=True), err=True)
        return 1
    finally:
        if handle.internal is not None:
            handle.internal._manager.close()

    ok = not report.errors and not flagged
    if as_json:
        payload: dict[str, Any] = {
            "schema_version": 1,
            "lineage": "required" if required else "optional",
            "metrics": len(pairs),
            "errors": report.errors,
            "warnings": report.warnings,
            "lint": {**lint, "flagged": [p.to_public() for p in flagged]},
            "ok": ok,
        }
        click.echo(json.dumps(payload, indent=2))
        return 0 if ok else 1

    say(
        f"Project root: {root}\n{len(pairs)} metric(s), lineage "
        f"{'required' if required else 'optional'}"
    )
    for warning in report.warnings:
        say(click.style(f"warning: {warning}", fg="yellow"))
    if report.errors:
        say(click.style(f"{len(report.errors)} lineage error(s):", fg="red", bold=True))
        for error in report.errors:
            say(click.style(f"  - {error}", fg="red"))
    else:
        say(click.style("static check OK", fg="green"))

    if lint["status"] == "skipped":
        say(click.style(f"\nlooks-derived lint skipped: {lint['reason']}", fg="yellow"))
    else:
        say(
            f"\nlooks-derived lint over {window}: {lint['metrics_scanned']} metric(s), "
            f"{lint['pairs_compared']} undeclared pair(s) compared"
        )
        for entry in lint["stale_confirmations"]:
            say(
                click.style(
                    f"warning: correlation.independent names a metric that isn't defined: "
                    f"{entry}",
                    fg="yellow",
                )
            )
        if flagged:
            say(click.style(f"{len(flagged)} pair(s) look derived:", fg="red", bold=True))
            for pair in flagged:
                say(_pair_line(pair))
            say(
                "\nDeclare the lineage (`lineage: {measure, slice}` on both), or, once "
                "you've checked they are unrelated, list the pair in detectkit_project.yml:\n"
                "  correlation:\n    independent:\n"
                + "".join(f"      - [{p.larger}, {p.smaller}]\n" for p in flagged)
            )
        else:
            say(click.style("no undeclared pair looks derived", fg="green"))
    return 0 if ok else 1

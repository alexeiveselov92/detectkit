"""The "looks derived" lint (RFC 0002 phase 3b): the engine, the reads, `dtk lineage check`."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from detectkit.control.derived import Series, lint_derived, lint_pair, seasonal_residual
from detectkit.utils.datetime_utils import now_utc_naive

H = 3600
N = 24 * 30  # 30 days, hourly
TS = np.arange(N, dtype=np.int64) * H + 1767225600  # 2026-01-01 UTC, epoch seconds


def _family(seed: int = 1) -> dict[str, np.ndarray]:
    """A total with a dominant (0.88) and a minor (0.12) slice, plus an unrelated metric."""
    rng = np.random.default_rng(seed)
    hod = (TS // H) % 24
    level = 1000 * (1 + 0.5 * np.sin(2 * np.pi * hod / 24))
    level = level * (1 + 0.15 * np.sin(2 * np.pi * np.arange(N) / (24 * 9)))
    big = 0.88 * level * (1 + 0.10 * rng.standard_normal(N))
    small = 0.12 * level * (1 + 0.10 * rng.standard_normal(N))
    other = 700 * (1 + 0.4 * np.cos(2 * np.pi * (hod + 7) / 24))
    other = other * (1 + 0.10 * rng.standard_normal(N))
    return {"total": big + small, "big": big, "small": small, "other": other}


def _series(values: dict[str, np.ndarray], interval: int = H) -> dict[str, Series]:
    return {n: Series(TS, v, interval) for n, v in values.items()}


# ── the pure engine ─────────────────────────────────────────────────────────


def test_a_pure_rhythm_leaves_no_residual() -> None:
    hod = (TS // H) % 24
    res = seasonal_residual(Series(TS, 100 + 50 * np.sin(2 * np.pi * hod / 24), H))
    assert np.isfinite(res).sum() > N - 4 * 24  # from the third day on
    assert np.nanmax(np.abs(res)) < 1e-9


@pytest.mark.parametrize("seed", range(1, 6))
def test_the_dominant_slice_is_flagged_and_the_minor_one_is_missed(seed: int) -> None:
    flagged, compared = lint_derived(_series(_family(seed)), lambda a, b: False)
    assert compared == 6
    assert [(p.larger, p.smaller) for p in flagged] == [("total", "big")]
    pair = flagged[0]
    assert set(pair.reasons) == {"contained", "moves_together"}
    assert pair.contained == 1.0 and 0.85 < pair.share < 0.91
    assert pair.residual_corr >= 0.95


def test_skipped_pairs_other_intervals_and_short_overlaps_are_not_compared() -> None:
    fam = _family()
    assert lint_derived(_series(fam), lambda a, b: {a, b} == {"total", "big"})[0] == []
    mixed = {**_series(fam), "big": Series(TS, fam["big"], 600)}
    assert lint_derived(mixed, lambda a, b: False) == ([], 3)
    short = Series(TS[:50], fam["big"][:50], H)
    assert lint_pair("total", Series(TS, fam["total"], H), "big", short) is None


def test_only_limits_the_lint_to_one_metrics_pairs() -> None:
    flagged, compared = lint_derived(_series(_family()), lambda a, b: False, only="other")
    assert (flagged, compared) == ([], 3)
    flagged, compared = lint_derived(_series(_family()), lambda a, b: False, only="big")
    assert compared == 3 and [p.smaller for p in flagged] == ["big"]


def test_an_identical_copy_is_flagged_as_contained() -> None:
    fam = _family()
    pair = lint_pair("a", Series(TS, fam["other"], H), "b", Series(TS, fam["other"].copy(), H))
    assert pair is not None and pair.share == 1.0 and pair.share_spread == 0.0


def test_flat_series_are_not_slices_of_each_other() -> None:
    """Case C-004: counts of configured items (1, 9, 21 for weeks) and a near-flat
    per-user average keep any share "stable"; that is no evidence of a slice."""
    rng = np.random.default_rng(4)
    flat = {
        "items_a": np.ones(N),
        "items_b": np.full(N, 9.0),
        "items_c": np.where(np.arange(N) < N // 2, 21.0, 22.0),
        "per_user_avg": 1.03 * (1 + 0.004 * rng.standard_normal(N)),
    }
    flagged, compared = lint_derived(_series(flat), lambda a, b: False)
    assert compared == 6 and flagged == []
    # A real slice next to them is still caught.
    flagged, _ = lint_derived(_series({**flat, **_family(4)}), lambda a, b: False)
    assert [(p.larger, p.smaller) for p in flagged] == [("total", "big")]


def test_the_config_refuses_a_bad_independent_entry() -> None:
    from detectkit.config.project_config import ProjectCorrelationConfig

    cfg = ProjectCorrelationConfig(independent=[["b", "a"], ["a", "b"]])
    assert cfg.independent == [["a", "b"]]
    assert cfg.independent_pairs() == {frozenset({"a", "b"})}
    for bad in (["a"], ["a", "a"], ["a", ""], ["a", "b", "c"]):
        with pytest.raises(ValueError, match="two different metric names"):
            ProjectCorrelationConfig(independent=[bad])


# ── the project: DuckDB state, the reads, the command ──────────────────────

duckdb = pytest.importorskip("duckdb")


def _write_project(root: Path, project_extra: dict[str, Any] | None = None) -> None:
    (root / "metrics").mkdir()
    project: dict[str, Any] = {"name": "p", "default_profile": "local", **(project_extra or {})}
    (root / "detectkit_project.yml").write_text(yaml.safe_dump(project))
    (root / "profiles.yml").write_text(
        yaml.safe_dump(
            {
                "default_profile": "local",
                "profiles": {"local": {"type": "duckdb", "path": str(root / "state.duckdb")}},
            }
        )
    )
    for name in _family():
        body = {
            "name": name,
            "interval": "1h",
            "query": f"SELECT 1 FROM raw.{name}",
            "detectors": [{"type": "mad"}],
        }
        (root / "metrics" / f"{name}.yml").write_text(yaml.safe_dump(body))


def _store(root: Path) -> None:
    from detectkit.database.duckdb_manager import DuckDBDatabaseManager
    from detectkit.database.internal_tables import InternalTablesManager

    db = DuckDBDatabaseManager(path=str(root / "state.duckdb"))
    internal = InternalTablesManager(db)
    internal.ensure_tables()
    # the data ends now, so every --window preset holds it
    end = now_utc_naive().replace(minute=0, second=0, microsecond=0)
    ts = np.array([np.datetime64(end - timedelta(hours=N - 1 - i), "ms") for i in range(N)])
    for name, values in _family().items():
        internal.save_datapoints(
            name,
            {
                "timestamp": ts,
                "value": values,
                "seasonality_data": np.array(["{}"] * N, dtype=object),
            },
            H,
            [],
        )
    db.close()


@pytest.fixture(scope="module")
def _stored(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("derived_template")
    _write_project(root)
    _store(root)
    return root


@pytest.fixture()
def project(_stored: Path, tmp_path: Path) -> Path:
    import shutil

    root = tmp_path / "p"
    shutil.copytree(_stored, root)
    profiles = yaml.safe_load((root / "profiles.yml").read_text())
    profiles["profiles"]["local"]["path"] = str(root / "state.duckdb")
    (root / "profiles.yml").write_text(yaml.safe_dump(profiles))
    return root


def _dtk(root: Path, monkeypatch: pytest.MonkeyPatch, *args: str):
    from click.testing import CliRunner

    from detectkit.cli.main import cli

    monkeypatch.chdir(root)
    try:
        runner = CliRunner(mix_stderr=False)  # click < 8.2 mixes stderr into stdout
    except TypeError:
        runner = CliRunner()
    return runner.invoke(cli, list(args))


def _text(run: Any) -> str:
    return run.output + (run.stderr if run.stderr_bytes is not None else "")


def _edit(root: Path, path: str, change: Any) -> None:
    data = yaml.safe_load((root / path).read_text())
    change(data)
    (root / path).write_text(yaml.safe_dump(data))


def test_dtk_lineage_check_flags_then_passes_once_declared(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = _dtk(project, monkeypatch, "lineage", "check", "--json")
    assert run.exit_code == 1, _text(run)
    out = json.loads(run.stdout)
    assert out["schema_version"] == 1 and out["ok"] is False and out["errors"] == []
    assert out["lint"]["status"] == "ran" and out["lint"]["pairs_compared"] == 6
    assert [(p["larger"], p["smaller"]) for p in out["lint"]["flagged"]] == [("total", "big")]

    text = _text(_dtk(project, monkeypatch, "lineage", "check"))
    assert "1 pair(s) look derived" in text and "- [total, big]" in text

    # declaring the family takes the pair (and every pair in it) out of the lint
    _edit(project, "metrics/total.yml", lambda d: d.update(lineage={"measure": "m"}))
    _edit(
        project,
        "metrics/big.yml",
        lambda d: d.update(lineage={"measure": "m", "slice": {"k": "big"}}),
    )
    run = _dtk(project, monkeypatch, "lineage", "check", "--json")
    assert run.exit_code == 0, _text(run)
    out = json.loads(run.stdout)
    assert out["ok"] is True and out["lint"]["pairs_compared"] == 5


def test_a_confirmed_independent_pair_passes_and_a_stale_one_warns(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _edit(
        project,
        "detectkit_project.yml",
        lambda d: d.update(correlation={"independent": [["big", "total"], ["gone", "total"]]}),
    )
    run = _dtk(project, monkeypatch, "lineage", "check", "--json")
    assert run.exit_code == 0, _text(run)
    assert json.loads(run.stdout)["lint"]["stale_confirmations"] == [["gone", "total"]]
    assert "isn't defined" in _text(_dtk(project, monkeypatch, "lineage", "check"))


def test_scopes_bound_the_lint(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _edit(project, "detectkit_project.yml", lambda d: d.update(correlation={"scope_tags": ["x"]}))
    _edit(project, "metrics/big.yml", lambda d: d.update(tags=["x"]))
    run = _dtk(project, monkeypatch, "lineage", "check", "--json")
    assert run.exit_code == 0, _text(run)
    assert json.loads(run.stdout)["lint"]["pairs_compared"] == 3  # big is alone in its scope


def test_get_related_metrics_shows_looks_derived_both_ways(project: Path) -> None:
    from detectkit.control.project import load_project
    from detectkit.control.queries import get_related_metrics

    h = load_project(project_root=project, selector="*", profile=None)
    try:
        total = get_related_metrics(h, "total")["looks_derived"]
        assert [(x["metric"], x["role"]) for x in total] == [("big", "part")]
        assert set(total[0]["reasons"]) == {"contained", "moves_together"}
        assert [
            (x["metric"], x["role"]) for x in get_related_metrics(h, "big")["looks_derived"]
        ] == [("total", "whole")]
        assert get_related_metrics(h, "other")["looks_derived"] == []
    finally:
        h.internal._manager.close()


def test_without_state_the_lint_is_skipped_and_usage_errors_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_project(tmp_path)
    run = _dtk(tmp_path, monkeypatch, "lineage", "check", "--json")
    assert run.exit_code == 0, _text(run)
    assert json.loads(run.stdout)["lint"]["status"] == "skipped"
    assert _dtk(tmp_path, monkeypatch, "lineage", "check", "--window", "1y").exit_code == 2
    # the plain command still lists the families, unchanged
    plain = _dtk(tmp_path, monkeypatch, "lineage", "--json")
    assert plain.exit_code == 0 and json.loads(plain.stdout)["metrics"] == 4

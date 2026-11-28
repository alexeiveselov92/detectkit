"""Tests for advisory autotune as a job (RFC 0001 phase 3d).

The advise module runs for real over a file-backed DuckDB project whose series
the real load step wrote. The MCP path runs end to end with the spawned job
replaced by a one-liner that prints a crafted result, so job results, their
persistence to ``_dtk_jobs``, the proposal preview and ``propose_autotune_result``
are real and no search runs twice.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
import yaml

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("httpx")

from click.testing import CliRunner  # noqa: E402

from detectkit.control import advise, proposals  # noqa: E402
from detectkit.control.errors import InvalidRequestError  # noqa: E402
from detectkit.control.jobs import RESULT_PREFIX, JobManager  # noqa: E402
from tests.unit.test_serve_proposals import (  # noqa: E402
    _call,
    _project,
    endpoint,  # noqa: E402,F401 - the fixture
)

METRIC = """# the orders metric
name: orders
interval: 1h
query: |
  SELECT ts AS timestamp,
         10 + 3 * sin(epoch(ts) / 21600.0) + (random() - 0.5) AS value
  FROM generate_series(TIMESTAMP '{{ dtk_start_time }}', TIMESTAMP '{{ dtk_end_time }}',
                       INTERVAL '{{ interval_seconds }} seconds') AS t(ts)
  WHERE ts < TIMESTAMP '{{ dtk_end_time }}'
loading_start_time: "2026-01-01 00:00:00"
loading_batch_size: 10000
detectors:
  - type: manual_bounds
    params:
      lower_bound: 0
  - type: mad
    params:
      threshold: 3.0
      window_size: 36
alerting:
  - channels: [slack]
    consecutive_anomalies: 3
    min_detectors: 1
autotune:
  folds: 2
  detector_types: [mad]
"""


def _write_project(root: Path) -> None:
    (root / "metrics").mkdir()
    (root / "detectkit_project.yml").write_text("name: proj\ndefault_profile: p\n")
    (root / "profiles.yml").write_text(
        "default_profile: p\nprofiles:\n  p:\n    type: duckdb\n    path: ./state.duckdb\n"
        "    internal_schema: detectkit\n    data_schema: main\n"
    )
    (root / "metrics" / "orders.yml").write_text(METRIC)


def _result(**over) -> dict:
    out = {
        "metric": "orders",
        "detector": {"type": "mad", "params": {"threshold": 4.5, "window_size": 48}},
        "detector_index": 1,
        "consecutive_anomalies": 2,
        "anomaly_window": None,
        "min_anomaly_share": None,
        "score": 0.71,
        "scoring_metric": "mcc",
        "mode": "unsupervised",
    }
    out.update(over)
    return out


# ── the job itself ──────────────────────────────────────────────────────────


def test_advise_runs_the_engine_read_only_and_prints_one_result(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from detectkit.cli.main import cli

    _write_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    loaded = CliRunner().invoke(
        cli, ["run", "--select", "orders", "--steps", "load", "--to", "2026-01-15"]
    )
    assert loaded.exit_code == 0, loaded.output
    before = sorted(p.name for p in tmp_path.rglob("*"))

    assert advise.main(["--metric", "orders"]) == 0
    out = capsys.readouterr().out.splitlines()
    results = [line for line in out if line.startswith(RESULT_PREFIX)]
    assert len(results) == 1 and out[-1] == results[0]
    result = json.loads(results[0][len(RESULT_PREFIX) :])
    assert result["metric"] == "orders" and result["detector"]["type"] == "mad"
    assert result["detector_index"] == 1  # the windowed detector, not the floor
    assert result["mode"] == "unsupervised" and result["n_points"] > 100
    # advisory: no __tuned file, no archive, nothing new in the project
    assert sorted(p.name for p in tmp_path.rglob("*")) == before

    assert advise.main(["--metric", "orders", "--from", "2030-01-01"]) == 1
    assert "no datapoints" in capsys.readouterr().out


def test_job_results_are_parsed_out_of_the_log(tmp_path: Path) -> None:
    jobs = JobManager()
    script = (
        "import json, time; time.sleep(0.3); print('working'); "
        f"print({RESULT_PREFIX!r} + json.dumps({{'a': 1}})); print('after')"
    )
    job = jobs.spawn_single(
        "autotune_advisory", "x", [sys.executable, "-c", script], cwd=tmp_path, env={}
    )
    assert job is not None
    blocked = jobs.spawn_single(
        "autotune_advisory", "x", [sys.executable, "-c", ""], cwd=tmp_path, env={}
    )
    assert blocked is None  # one advisory autotune per project at a time
    assert not jobs.pipeline_active()  # an advisory job never holds the pipeline gate
    job.proc.wait()
    for _ in range(100):
        if job.status != "running":
            break
        time.sleep(0.02)
    snap = jobs.snapshot(job)
    assert snap["result"] == {"a": 1} and snap["lines"] == ["working", "after"]


# ── the proposal ────────────────────────────────────────────────────────────


def test_plan_autotune_merges_into_the_tuned_slot(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (tmp_path / "metrics" / "orders.yml").write_text(METRIC)
    from detectkit.cli.commands.run import select_metrics

    project.replace_metrics(select_metrics("*", tmp_path))
    store = proposals.LocalStore(lambda _p: JobManager())

    change = proposals.plan_autotune(project, store, "orders", _result())
    data = yaml.safe_load(change.text)
    assert data["detectors"][0] == {"type": "manual_bounds", "params": {"lower_bound": 0}}
    assert data["detectors"][1]["params"] == {"threshold": 4.5, "window_size": 48}
    assert data["alerting"][0]["consecutive_anomalies"] == 2
    assert data["alerting"][0]["min_detectors"] == 1 and "anomaly_window" not in data["alerting"][0]
    assert "query: |" in change.text  # SQL stays a readable block
    assert change.summary == "apply autotune to orders: mad (threshold=4.5, window_size=48)"

    shared = proposals.plan_autotune(
        project, store, "orders", _result(anomaly_window="21600s", min_anomaly_share=0.5)
    )
    block = yaml.safe_load(shared.text)["alerting"][0]
    assert block["anomaly_window"] == "21600s" and block["min_anomaly_share"] == 0.5

    with pytest.raises(InvalidRequestError, match="not 'orders'"):
        proposals.plan_autotune(project, store, "orders", _result(metric="other"))
    with pytest.raises(InvalidRequestError, match="doesn't apply"):
        proposals.plan_autotune(
            project, store, "orders", _result(detector={"type": "mad", "params": {"x": 1}})
        )


# ── end to end through the MCP endpoint ─────────────────────────────────────


def test_run_autotune_to_proposal_end_to_end(
    endpoint, tmp_path: Path, monkeypatch  # noqa: F811
) -> None:
    import detectkit.control.commands as control_commands

    payload = json.dumps(_result())
    seen: dict = {}

    def fake_argv(**kw):
        seen.update(kw)
        script = (
            "import sys, time; time.sleep(float(sys.argv[1])); "
            f"print('searching'); print({RESULT_PREFIX!r} + sys.argv[2])"
        )
        return [sys.executable, "-c", script, "0.4", payload]

    monkeypatch.setattr(control_commands, "advise_argv", fake_argv)
    client, _internal = endpoint("local")
    (tmp_path / "metrics" / "orders.yml").write_text(METRIC)
    labels = 'metric: orders\nincidents:\n  - {at: "2026-01-05 10:00:00"}\n'
    with client:
        denied = _call(client, "run_autotune", {"metric": "orders"}, "someone@example.com")
        assert denied["isError"] and "editor" in denied["content"][0]["text"]
        bad = _call(
            client,
            "run_autotune",
            {"metric": "orders", "labels_yaml": "incidents: [{start: nope}]"},
            "ed@example.com",
        )
        assert bad["isError"] and "invalid incident labels" in bad["content"][0]["text"]
        started = _call(
            client,
            "run_autotune",
            {"metric": "orders", "labels_yaml": labels, "scoring": "event_f1"},
            "ed@example.com",
        )
        assert started["isError"] is False, started["content"][0]["text"]
        job_id = started["structuredContent"]["job_id"]
        assert seen["scoring"] == "event_f1" and Path(seen["labels_path"]).read_text() == labels
        busy = _call(client, "run_autotune", {"metric": "orders"}, "ed@example.com")
        assert busy["isError"] and "already running" in busy["content"][0]["text"]
        for _ in range(100):
            job = _call(client, "get_job", {"job_id": job_id}, None)["structuredContent"]
            if job["status"] != "running":
                break
            time.sleep(0.05)
        assert job["status"] == "done" and job["result"]["score"] == 0.71
        assert job["proposal"]["available"] is True
        assert "threshold: 4.5" in job["proposal"]["proposed_yaml"]
        listed = _call(client, "list_jobs", {}, None)["structuredContent"]["jobs"]
        assert listed[0]["has_result"] is True and "result" not in listed[0]
        reader = _call(client, "propose_autotune_result", {"job_id": job_id}, "someone@example.com")
        assert reader["isError"]
        ok = _call(client, "propose_autotune_result", {"job_id": job_id}, "ed@example.com")
        assert ok["isError"] is False, ok["content"][0]["text"]
        assert ok["structuredContent"]["applied"] is True
    data = yaml.safe_load((tmp_path / "metrics" / "orders.yml").read_text())
    assert data["detectors"][1]["params"]["threshold"] == 4.5
    assert list((tmp_path / "metrics" / ".history").rglob("*.yml"))

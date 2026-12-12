"""The tune cockpit on the platform (RFC 0001 phase 4d).

Pinned here: ``/tune/{project}/{metric}?payload=1`` serves the ``dtk tune`` cockpit's
payload (the metric page's Tune tab mounts it; a plain visit redirects there) over the
served state database, with Apply only for editors on a server that takes config
changes and Save incidents only for an identified viewer; anyone else gets a preview.
Apply posts the cockpit's own body to ``…/metrics/{m}/tune/apply``, which merges the
knobs into the YAML through the config store (audited as ``propose_tuned_config``);
Save incidents posts ``{name, yaml}`` to ``…/tune/labels``; Run autotune starts the
advisory job over the shown window, and its poll answers in ``dtk tune``'s shape.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("duckdb")
pytest.importorskip("mcp")
pytest.importorskip("uvicorn")

from starlette.testclient import TestClient  # noqa: E402

from tests.unit.test_serve_api import AUTH, HEADER  # noqa: E402
from tests.unit.test_serve_api_writes import BASE, EDITOR, OPERATOR, READER, _post  # noqa: E402
from tests.unit.test_serve_config_side import _app  # noqa: E402

LABELS = """metric: orders
incidents:
  - {start: "2026-01-01 01:00:00", end: "2026-01-01 01:30:00", label: spike}
"""


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    with _app(tmp_path, monkeypatch, config_writes="local") as c:
        yield c, tmp_path


def _payload(c: TestClient, who: str | None, metric: str = "orders") -> dict[str, Any]:
    headers = {**AUTH, **({HEADER: who} if who else {})}
    res = c.get(f"/tune/alpha/{metric}?payload=1", headers=headers)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("application/json")
    return json.loads(res.text)


def test_an_editor_gets_apply_and_save_incidents(client) -> None:
    c, _root = client
    p = _payload(c, EDITOR)
    assert p["metric"] == "orders" and len(p["points"]) > 0
    assert p["save_url"] == f"{BASE}/metrics/orders/tune/apply"
    assert p["labels_save_url"] == f"{BASE}/metrics/orders/tune/labels"
    assert p["apply_mode"] == "local"
    assert p["autotune_url"] == f"{BASE}/metrics/orders/tune/autotune"
    assert "autotune_note" not in p


def test_a_reader_saves_incidents_but_previews_the_knobs(client) -> None:
    c, _root = client
    p = _payload(c, READER)
    assert p["save_url"] is None and p["labels_save_url"]
    assert "editor role" in p["preview_note"] and "editor role" in p["autotune_note"]
    anon = _payload(c, None)
    assert anon["save_url"] is None and anon["labels_save_url"] is None


def test_without_config_changes_the_cockpit_is_a_preview(tmp_path: Path, monkeypatch) -> None:
    with _app(tmp_path, monkeypatch, config_writes=None) as c:
        p = _payload(c, OPERATOR)
    assert p["save_url"] is None and p["labels_save_url"] is None
    assert "no config changes" in p["preview_note"]


def test_unknown_metric_and_bad_paths(client) -> None:
    c, _root = client
    h = {**AUTH, HEADER: EDITOR}
    assert c.get("/tune/alpha/nope?payload=1", headers=h).status_code == 404
    assert c.get("/tune/alpha", headers=h).status_code == 404
    assert c.get("/tune/alpha/orders", headers={HEADER: EDITOR}).status_code == 401


def test_a_plain_visit_lands_on_the_metric_page_tune_tab(client) -> None:
    c, _root = client
    res = c.get("/tune/alpha/orders", headers={**AUTH, HEADER: EDITOR}, follow_redirects=False)
    assert res.status_code == 307
    assert res.headers["location"] == "/ui/alpha?metric=orders&tab=tune"


def test_apply_merges_the_knobs_through_the_store(client) -> None:
    c, root = client
    body = {
        "detectors": [{"index": 0, "type": "mad", "params": {"threshold": 4.5}}],
        "consecutive_anomalies": 2,
        "anomaly_window": None,
        "min_anomaly_share": None,
    }
    assert _post(c, "/metrics/orders/tune/apply", body, who=READER).status_code == 403
    res = _post(c, "/metrics/orders/tune/apply", body)
    assert res.status_code == 200, res.text
    saved = yaml.safe_load((root / "metrics" / "orders.yml").read_text())
    assert saved["detectors"][0]["params"]["threshold"] == 4.5
    assert saved["alerting"][0]["consecutive_anomalies"] == 2
    again = _post(c, "/metrics/orders/tune/apply", body)
    assert again.status_code == 400 and "matches the current config" in again.json()["error"]
    bad = _post(c, "/metrics/orders/tune/apply", {"detectors": [{"type": "nosuch"}]})
    assert bad.status_code == 400
    audit = c.get(f"{BASE}/audit?limit=20", headers={**AUTH, HEADER: OPERATOR}).json()
    rows = [(r["action"], r["actor"], r["result"]) for r in audit["records"]]
    assert ("propose_tuned_config", EDITOR, "ok") in rows
    assert ("propose_tuned_config", READER, "denied") in rows


def test_save_incidents_writes_a_labels_file(client) -> None:
    c, root = client
    res = _post(c, "/metrics/orders/tune/labels", {"name": "review", "yaml": LABELS}, who=READER)
    assert res.status_code == 200, res.text
    files = list((root / "incidents" / "orders").glob("orders-review-*.yml"))
    assert len(files) == 1
    # The next cockpit opens seeded with them.
    assert _payload(c, EDITOR)["incidents"]


def test_run_autotune_is_a_job_the_cockpit_polls(client, monkeypatch) -> None:
    """Run autotune starts the advisory job over the shown window; the poll re-seeds."""
    import detectkit.control.commands as control_commands
    from detectkit.control.jobs import RESULT_PREFIX

    seen: dict[str, Any] = {}
    result = {
        "metric": "orders",
        "detector": {"type": "mad", "params": {"threshold": 4.5, "window_size": 48}},
        "detector_index": 0,
        "consecutive_anomalies": 2,
        "anomaly_window": "1h",
        "min_anomaly_share": 0.5,
        "score": 0.8,
        "scoring_metric": "f1",
        "mode": "supervised",
        "n_points": 12,
        "n_candidates": 9,
        "decision_log": ["picked mad"],
    }

    def fake_argv(**kw: Any) -> list[str]:
        seen.update(kw)
        line = RESULT_PREFIX + json.dumps(result)
        return [sys.executable, "-c", f"print('searching'); print({line!r})"]

    monkeypatch.setattr(control_commands, "advise_argv", fake_argv)
    c, _root = client
    assert _payload(c, EDITOR)["autotune_url"] == f"{BASE}/metrics/orders/tune/autotune"
    assert _payload(c, READER)["autotune_url"] is None
    window = {"start": 1767225600000, "end": 1767229200000}  # 2026-01-01 00:00 → 01:00
    denied = _post(c, "/metrics/orders/tune/autotune", {"yaml": LABELS, "window": window}, READER)
    assert denied.status_code == 403
    res = _post(c, "/metrics/orders/tune/autotune", {"yaml": LABELS, "window": window})
    assert res.status_code == 200, res.text
    started = res.json()
    assert started["poll_url"].endswith(f"/tune/autotune/{started['job_id']}")
    assert seen["from_date"] == "2026-01-01 00:00:00"
    assert seen["to_date"] == "2026-01-01 01:10:00"  # one interval past the last shown point
    assert seen["labels_path"]  # the marked incidents supervise the search
    for _ in range(100):
        polled = c.get(started["poll_url"], headers={**AUTH, HEADER: EDITOR}).json()
        if polled["status"] != "running":
            break
        time.sleep(0.05)
    assert polled["status"] == "done", polled
    reseed = polled["result"]
    assert reseed["detector"]["type"] == "mad" and reseed["detector"]["threshold"] == 4.5
    assert reseed["anomaly_window_points"] == 6  # 1h over a 10min grid
    assert reseed["consecutive_anomalies"] == 2 and reseed["mode"] == "supervised"

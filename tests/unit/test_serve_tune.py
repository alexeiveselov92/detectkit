"""The tune cockpit on the platform (RFC 0001 phase 4d).

Pinned here: ``/tune/{project}/{metric}`` serves the ``dtk tune`` cockpit over the
served state database, with Apply only for editors on a server that takes config
changes and Save incidents only for an identified viewer; anyone else gets a preview.
Apply posts the cockpit's own body to ``…/metrics/{m}/tune/apply``, which merges the
knobs into the YAML through the config store (audited as ``propose_tuned_config``);
Save incidents posts ``{name, yaml}`` to ``…/tune/labels``.
"""

from __future__ import annotations

import json
import re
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
    res = c.get(f"/tune/alpha/{metric}", headers=headers)
    assert res.status_code == 200, res.text
    found = re.search(r"window\.__DTK_TUNE_PAYLOAD__\s*=\s*(\{.*?\});\s*</script>", res.text, re.S)
    if found is None:  # the renderer's own boot shape
        found = re.search(r'<script type="application/json"[^>]*>(.*?)</script>', res.text, re.S)
    assert found, res.text[:400]
    return json.loads(found.group(1).replace("<\\/", "</"))


def test_an_editor_gets_apply_and_save_incidents(client) -> None:
    c, _root = client
    p = _payload(c, EDITOR)
    assert p["metric"] == "orders" and len(p["points"]) > 0
    assert p["save_url"] == f"{BASE}/metrics/orders/tune/apply"
    assert p["labels_save_url"] == f"{BASE}/metrics/orders/tune/labels"
    assert p["apply_mode"] == "local" and p["autotune_url"] is None
    assert "run_autotune" in p["autotune_note"]


def test_a_reader_saves_incidents_but_previews_the_knobs(client) -> None:
    c, _root = client
    p = _payload(c, READER)
    assert p["save_url"] is None and p["labels_save_url"]
    assert "editor role" in p["preview_note"]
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
    assert c.get("/tune/alpha/nope", headers=h).status_code == 404
    assert c.get("/tune/alpha", headers=h).status_code == 404
    assert c.get("/tune/alpha/orders", headers={HEADER: EDITOR}).status_code == 401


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

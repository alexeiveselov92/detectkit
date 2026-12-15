"""The RFC 0004 pages' reads and routes (v0.99.0).

Pinned here:
- ``control/describe.py``: the "Watched by" words for a seasonal windowed detector,
  bounds, the alert rule and the delivery line, and the short label;
- ``metric_entries`` carries ``watch`` / ``description`` / ``measure``;
- ``metric_history`` lists the ``metrics/.history`` and ``incidents`` files, and
  ``metric_history_file`` serves only those (no path escape);
- ``metric_report_payload`` is the report's data, JSON-safe;
- ``event_deviation`` answers one line per member, gap = (value − band centre) / |centre|;
- the ``dtk ui`` routes: report, history, tune payload + Apply in place (the page
  keeps tuning, the handle's config refreshes), the manifest and the public icons.
"""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from detectkit.config.metric_config import MetricConfig
from detectkit.control import queries as q
from detectkit.control.describe import describe_metric, duration_words
from detectkit.ui.html import manifest_json, render_ui_html

from .test_ui_server import _build, _get, _post, _real_metrics, _serve, _teardown, _write_metric_file


def _config(**over: object) -> MetricConfig:
    data: dict = {
        "name": "sessions_eu",
        "interval": "10min",
        "query": "SELECT 1",
        "loading_delay": "15min",
        "detectors": [
            {"type": "mad", "params": {"window_size": 4320, "seasonality_components": ["hour"]}},
            {"type": "manual_bounds", "params": {"lower_bound": 0}},
        ],
        "alerting": [
            {
                "channels": ["ops"],
                "min_detectors": 2,
                "consecutive_anomalies": 2,
                "direction": "down",
                "alert_cooldown": "1h",
            }
        ],
    }
    data.update(over)
    return MetricConfig.model_validate(data)


def test_the_describer_says_how_a_metric_is_watched() -> None:
    d = describe_metric(_config(), 900)
    assert d["short"] == "mad + bounds · by hour of day"
    lines = {line["key"]: line for line in d["lines"]}
    assert lines["Expected value"]["text"] == (
        "The median of the same hour of day over the last 30 days, ± 3 typical deviations."
    )
    assert "window 4320 (30 days)" in lines["Expected value"]["cfg"]
    assert lines["Hard limits"]["text"] == "Never below 0."
    assert lines["Alerts when"]["text"] == "All detectors agree, for 2 points in a row, only on drops."
    assert lines["Alerts when"]["cfg"] == "min_detectors 2 · consecutive 2 · down"
    assert lines["Data and delivery"]["text"] == (
        "Every 10 min, read 15 min late. Sent to ops; repeats after 1h at most."
    )


def test_the_describer_without_alerting_or_seasonality() -> None:
    d = describe_metric(
        _config(detectors=[{"type": "zscore", "params": {"window_size": 6}}], alerting=None)
    )
    assert d["short"] == "zscore"
    keys = [line["key"] for line in d["lines"]]
    assert keys == ["Expected value", "Data and delivery"]
    assert d["lines"][0]["text"].startswith("The mean of every point over the last 1 hour")
    assert d["lines"][-1]["text"].endswith("No alerts are sent.")
    assert [duration_words(s) for s in (600, 3600, 86400 * 14, 45)] == [
        "10 min",
        "1 hour",
        "2 weeks",
        "45 s",
    ]


def test_metric_entries_carry_the_describer(tmp_path: Path) -> None:
    server, _url = _build(tmp_path, metrics=_real_metrics(tmp_path, ["orders"]))
    _serve(server)  # _teardown's shutdown() waits for a running serve loop
    try:
        entry = q.metric_entries(server.session)[0]
        assert entry["watch"]["short"] == "no detectors"
        assert entry["description"] is None and entry["measure"] is None
    finally:
        _teardown(server)


def test_history_lists_archived_files_and_serves_only_them(tmp_path: Path) -> None:
    server, _url = _build(tmp_path, metrics=_real_metrics(tmp_path, ["orders"]))
    _serve(server)  # _teardown's shutdown() waits for a running serve loop
    try:
        hist = tmp_path / "metrics" / ".history" / "orders"
        hist.mkdir(parents=True)
        (hist / "orders-20261201T000000.yml").write_text("name: orders\n", encoding="utf-8")
        (hist / "orders-20261202T000000-deleted.yml").write_text("x: 1\n", encoding="utf-8")
        labels = tmp_path / "incidents" / "orders"
        labels.mkdir(parents=True)
        (labels / "orders-review.yml").write_text("metric: orders\n", encoding="utf-8")
        h = q.metric_history(server.session, "orders")
        assert {v["kind"] for v in h["versions"]} == {"version", "deleted"}
        assert [f["name"] for f in h["labels"]] == ["orders-review.yml"]
        text = q.metric_history_file(
            server.session, "orders", "metrics/.history/orders/orders-20261201T000000.yml"
        )
        assert text["text"] == "name: orders\n"
        for bad in ("metrics/orders.yml", "../outside.yml", "metrics/.history/orders/../../orders.yml"):
            with pytest.raises(q.NotFoundError):
                q.metric_history_file(server.session, "orders", bad)
    finally:
        _teardown(server)


def test_report_payload_and_deviation(tmp_path: Path, monkeypatch) -> None:
    server, _url = _build(tmp_path)
    _serve(server)
    try:
        payload = q.metric_report_payload(server.session, "orders", "all")
        assert payload["metric"] == "orders" and payload["points"]
        json.dumps(payload, allow_nan=False)  # JSON-safe for every door

        event = {
            "id": "e1",
            "start": "2026-01-01T05:00:00Z",
            "end": "2026-01-01T07:00:00Z",
            "open": False,
            "members": [
                {
                    "metric": "orders",
                    "role": "headline",
                    "kind": "anomaly",
                    "start": "2026-01-01T05:00:00Z",
                    "end": "2026-01-01T07:00:00Z",
                    "deviation": -0.3,
                }
            ],
        }
        monkeypatch.setattr(q, "get_anomaly_event", lambda *_a, **_k: event)
        dev = q.event_deviation(server.session, "e1", "all")
        (member,) = dev["members"]
        assert member["metric"] == "orders" and member["points"]
        # the stub's band is 9..11 around a flat 10: no gap anywhere
        assert {v for _t, v in member["points"] if v is not None} == {0.0}
        assert dev["start"] == event["start"] and dev["alerts"] == []
    finally:
        _teardown(server)


def test_ui_routes_for_the_metric_page(tmp_path: Path) -> None:
    path = _write_metric_file(
        tmp_path,
        "orders",
        "name: orders\ninterval: 1h\nquery: \"SELECT 1\"\n"
        "detectors:\n  - type: mad\n    params:\n      window_size: 48\n",
    )
    server, url = _build(tmp_path, metrics=[(path, MetricConfig.from_yaml_file(path))])
    _serve(server)
    try:
        base, token = url.split("/?")[0], url.split("token=")[1]
        report = json.loads(_get(f"{base}/api/report/orders?token={token}&window=all").read())
        assert report["metric"] == "orders"
        history = json.loads(_get(f"{base}/api/history/orders?token={token}").read())
        assert history["versions"] == [] and history["metric"] == "orders"

        tune = json.loads(_get(f"{base}/api/tune-payload/orders?token={token}").read())
        assert tune["save_url"] == f"/api/tune/orders/apply?token={token}"
        assert tune["labels_save_url"].startswith("/api/tune/orders/labels?")
        assert tune["apply_mode"] == "local"

        body = {"detectors": [{"index": 0, "type": "mad", "params": {"window_size": 96}}]}
        res = json.loads(_post(f"{base}{tune['save_url']}", body).read())
        assert res["updated"] and res["archived"]
        assert "window_size: 96" in path.read_text(encoding="utf-8")
        # the handle's config follows the file, so the next read sees the new knob
        cfg = server.session.metrics_by_name["orders"][1]
        assert cfg.detectors[0].params["window_size"] == 96
        assert any(m["name"] == "orders" for m in res["metrics"])
        with pytest.raises(urllib.error.HTTPError) as ei:
            _post(f"{base}/api/tune/orders/apply?token={token}", {"detectors": [{"type": "nosuch"}]})
        assert ei.value.code == 400

        manifest = json.loads(_get(f"{base}/manifest.webmanifest?token={token}").read())
        assert manifest["display"] == "standalone" and token in manifest["start_url"]
        assert _get(f"{base}/icon-192.png").read()[:4] == b"\x89PNG"  # no token needed
        with pytest.raises(urllib.error.HTTPError) as ei:
            _get(f"{base}/manifest.webmanifest")
        assert ei.value.code == 403
    finally:
        _teardown(server)


def test_the_shell_links_the_manifest() -> None:
    html = render_ui_html({"project": "p", "metrics": []}, manifest_href="manifest.webmanifest?token=t")
    assert 'rel="manifest" href="manifest.webmanifest?token=t"' in html
    assert 'name="theme-color"' in html
    assert json.loads(manifest_json("p", start_url="/ui/p"))["start_url"] == "/ui/p"


def test_the_manifest_is_fetched_with_the_login_cookie() -> None:
    """Behind a sign-in gateway the manifest request must carry the session cookie.

    A browser fetches ``<link rel="manifest">`` without credentials unless the link
    says ``crossorigin="use-credentials"``; behind an auth proxy that request is
    redirected to the login page, the manifest never loads and the app can't be
    installed.
    """
    html = render_ui_html({"project": "p", "metrics": []}, manifest_href="m.webmanifest")
    link = next(line for line in html.splitlines() if 'rel="manifest"' in line)
    assert 'crossorigin="use-credentials"' in link


def test_the_serve_manifest_scope_contains_its_start_url() -> None:
    """``dtk serve`` starts at ``/ui/<p>`` (no slash); a ``./`` scope resolves to
    ``/ui/<p>/``, which that start URL is outside of, and the browser drops it."""
    manifest = json.loads(manifest_json("p q", start_url="/ui/p%20q", scope="/ui/p%20q"))
    assert manifest["start_url"].startswith(manifest["scope"])
    assert json.loads(manifest_json("p"))["scope"] == "./"

"""The project's metric map (`get_metric_relations`), the web's Families view."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.unit.test_lineage import _handle, _project


def test_families_shared_tables_and_unattached(tmp_path: Path) -> None:
    pytest.importorskip("sqlglot")
    from detectkit.control.relations_map import get_metric_relations

    root = _project(
        tmp_path,
        {
            "purchases": {"measure": "purchases"},
            "purchases__a": {"measure": "purchases", "slice": {"provider": "a"}},
            "purchases__a_web": {"measure": "purchases", "slice": {"provider": "a", "os": "web"}},
            "conv": {"ratio": {"numerator": "purchases", "denominator": "visits"}},
            "rooms": None,
            "rooms__copy": None,  # reads raw.rooms too
        },
    )
    out = get_metric_relations(_handle(root))
    assert out["metrics"] == 6
    fam = {f["measure"]: f for f in out["families"]}
    p = fam["purchases"]
    assert p["total"] == "purchases"
    # coarse to fine: the total, then one key, then two
    assert [m["metric"] for m in p["members"]] == ["purchases", "purchases__a", "purchases__a_web"]
    assert p["ratios"] == [{"metric": "conv", "role": "numerator"}]
    assert fam["visits"]["total"] is None and fam["visits"]["ratios"][0]["role"] == "denominator"
    assert out["unattached"] == ["rooms", "rooms__copy"]
    assert {"table": "raw.rooms", "metrics": ["rooms", "rooms__copy"]} in out["same_source"]
    # no state: no learned links, and the lint only runs on ask (then empty without state)
    assert out["learned"] == [] and out["looks_derived"] is None
    assert get_metric_relations(_handle(root), derived=True)["looks_derived"] == []
    assert out["independent"] == [] and out["learned_links_used"] is False
    assert out["alert_grouping"] is False


def test_a_shared_dimension_relates_nobody(tmp_path: Path) -> None:
    pytest.importorskip("sqlglot")
    from detectkit.control.relations_map import get_metric_relations

    root = _project(tmp_path, {f"m{i}": None for i in range(5)})
    for path in (root / "metrics").glob("*.yml"):
        body = yaml.safe_load(path.read_text())
        body["query"] = f"SELECT * FROM raw.{body['name']} JOIN dims.calendar USING ts"
        path.write_text(yaml.safe_dump(body))
    out = get_metric_relations(_handle(root))
    assert out["shared_tables"] == ["dims.calendar"] and out["same_source"] == []

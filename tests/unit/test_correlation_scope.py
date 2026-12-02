"""``correlation.scope_tags`` (RFC 0002): the project split into correlation scopes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from detectkit.cli.commands.run import select_metrics
from detectkit.config.project_config import ProjectConfig, ProjectCorrelationConfig


def test_scope_tags_default_to_one_scope() -> None:
    config = ProjectConfig(name="p", default_profile="x")
    assert config.correlation.scope_tags == []
    assert config.correlation.scopes_of(["anything"]) == frozenset({""})


def test_scope_tags_are_cleaned_and_validated() -> None:
    c = ProjectCorrelationConfig(scope_tags=[" a", "b", "a"])
    assert c.scope_tags == ["a", "b"]
    assert c.scopes_of(["b", "x", "a"]) == frozenset({"a", "b"})
    assert c.scopes_of(["x"]) == frozenset({""})  # the rest scope
    assert c.scopes_of(None) == frozenset({""})
    with pytest.raises(ValidationError, match="non-empty"):
        ProjectCorrelationConfig(scope_tags=["a", " "])


def _project(root: Path, scope_tags: list[str] | None) -> Any:
    from detectkit.control.project import ProjectHandle

    (root / "metrics").mkdir()
    project: dict[str, Any] = {"name": "p", "default_profile": "x"}
    if scope_tags is not None:
        project["correlation"] = {"scope_tags": scope_tags}
    (root / "detectkit_project.yml").write_text(yaml.safe_dump(project))
    # Product a: four metrics, each joining one calendar grid.
    # Product b: b0 and b1 read one events table; so does the untagged x.
    specs = {
        **{
            f"a{i}": (["a"], f"SELECT * FROM raw.a{i} JOIN dims.calendar USING ts")
            for i in range(4)
        },
        "b0": (["b"], "SELECT * FROM raw.events WHERE k = 0"),
        "b1": (["b"], "SELECT * FROM raw.events WHERE k = 1"),
        "b2": (["b"], "SELECT * FROM raw.b2"),
        "x": ([], "SELECT * FROM raw.events"),
        "y": ([], "SELECT * FROM raw.y"),
    }
    for name, (tags, sql) in specs.items():
        body: dict[str, Any] = {
            "name": name,
            "interval": "10min",
            "query": sql,
            **({"tags": tags} if tags else {}),
            "detectors": [{"type": "mad"}],
        }
        if name == "a0":
            body["lineage"] = {"measure": "m"}
        if name == "y":
            body["lineage"] = {"measure": "m", "slice": {"k": "y"}}
        (root / "metrics" / f"{name}.yml").write_text(yaml.safe_dump(body))
    selected = select_metrics("*", root)
    return ProjectHandle(
        project_root=root,
        project_config=ProjectConfig.from_yaml_file(root / "detectkit_project.yml"),
        profiles_config=None,
        internal=None,
        profile_name=None,
        selector="*",
        metrics_by_name={c.name: (p, c) for p, c in selected},
        tables_ready=False,
    )


def test_without_scopes_the_whole_project_is_one_scope(tmp_path: Path) -> None:
    pytest.importorskip("sqlglot")
    from detectkit.control.queries import get_related_metrics

    h = _project(tmp_path, None)
    a0 = get_related_metrics(h, "a0")
    # 4 of 9 metrics read the calendar: under half, so it reads as a common cause
    assert a0["shared_tables"] == [] and len(a0["same_source"]) == 3
    assert a0["scope_metrics"] == 9
    b0 = get_related_metrics(h, "b0")
    assert [r["metric"] for r in b0["same_source"]] == ["b1", "x"]


def test_scopes_split_same_source_and_judge_shared_tables_per_scope(tmp_path: Path) -> None:
    pytest.importorskip("sqlglot")
    from detectkit.control.queries import get_related_metrics
    from detectkit.control.relations import relation_pairs

    h = _project(tmp_path, ["a", "b"])
    a0 = get_related_metrics(h, "a0")
    # in product a every metric reads the calendar: a shared dimension there
    assert a0["shared_tables"] == ["dims.calendar"] and a0["same_source"] == []
    assert a0["scope_metrics"] == 4
    b0 = get_related_metrics(h, "b0")
    assert [r["metric"] for r in b0["same_source"]] == ["b1"]  # x is in the rest scope
    assert get_related_metrics(h, "x")["scope_metrics"] == 2  # x and y

    pairs = relation_pairs(h, [c for _p, c in h.metrics])
    assert pairs[frozenset({"b0", "b1"})]["reason"] == "same_source"
    assert frozenset({"b0", "x"}) not in pairs
    # declared lineage crosses scopes
    assert pairs[frozenset({"a0", "y"})]["reason"] == "lineage"

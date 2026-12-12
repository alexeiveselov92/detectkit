"""The agent guides and the project-free MCP tools (RFC 0005)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from detectkit import agent

GUIDES = {"overview", "cli", "project", "metrics", "detectors", "alerting", "autotune"}
WORKFLOWS = {"setup-project", "new-metric", "tune", "autotune", "feedback"}
# The texts must read the same in any agent: no vendor names, no Claude Code layout.
VENDOR = re.compile(r"\.claude/|CLAUDE\.md|\bskills?\b|init-claude", re.IGNORECASE)
MAX_CHARS = 40_000


def test_the_topic_set_is_exact() -> None:
    topics = set(agent.load_guides())
    assert topics == GUIDES | {f"workflow/{w}" for w in WORKFLOWS}


def test_every_guide_has_a_summary_and_stays_readable() -> None:
    for g in agent.load_guides().values():
        assert g.summary, g.topic
        assert len(g.body) < MAX_CHARS, g.topic
        assert not g.body.startswith("---"), g.topic  # frontmatter stripped


def test_every_reference_resolves_to_a_topic() -> None:
    topics = agent.load_guides()
    for g in topics.values():
        for kind, name in agent.references(g.body):
            key = name if kind == "guide" else f"workflow/{name}"
            assert key in topics, (g.topic, kind, name)


def test_the_texts_name_no_vendor_layout() -> None:
    allowed = {  # a line may name a client as an example, or the deprecated command
        "Deprecated: writes these guides as Claude Code files",
        "Filed via the dtk init-claude assistant",
        "any MCP client: Claude Code",
        "claude mcp add detectkit",
    }
    for g in agent.load_guides().values():
        for line in g.body.splitlines():
            if VENDOR.search(line) and not any(a in line for a in allowed):
                pytest.fail(f"{g.topic}: {line.strip()}")
    assert not VENDOR.search(agent.instructions())


def test_rendering_turns_tokens_into_topic_names() -> None:
    text = agent.get_guide("workflow/new-metric")["markdown"]
    assert not agent.references(text)
    assert "the `metrics` guide" in text and "the `workflow/tune` guide" in text


def test_get_guide_by_section_and_short_workflow_name() -> None:
    whole = agent.get_guide("alerting")
    part = agent.get_guide("alerting", "cooldown")
    assert part["section"].startswith("Cooldown")
    assert part["markdown"].startswith("## Cooldown")
    assert len(part["markdown"]) < len(whole["markdown"])
    assert agent.get_guide("new-metric")["topic"] == "workflow/new-metric"
    assert agent.get_guide("metrics.md")["topic"] == "metrics"
    with pytest.raises(agent.GuideNotFound, match="Topics:"):
        agent.get_guide("nope")
    with pytest.raises(agent.GuideNotFound, match="Sections:"):
        agent.get_guide("alerting", "no such heading")


def test_sections_ignore_headings_inside_code_blocks() -> None:
    body = "## Real\n\n```yaml\n## not a heading\n```\n\n## Next\n"
    assert [h for h, _a, _b in agent._sections(body)] == ["Real", "Next"]


def test_search_finds_a_field_and_ranks_the_heading_first() -> None:
    res = agent.search_guides("loading_delay")
    assert res["total"] >= 1
    assert all("loading_delay" in r["snippet"] or r["section"] for r in res["results"])
    top = agent.search_guides("cooldown", limit=3)["results"]
    assert top[0]["topic"] == "alerting" and "Cooldown" in top[0]["section"]
    assert len(top) <= 3
    with pytest.raises(agent.GuideNotFound):
        agent.search_guides("  ")


def test_list_guides_is_json_safe_and_complete() -> None:
    listing = agent.list_guides()
    json.dumps(listing)
    assert {r["topic"] for r in listing["guides"]} == set(agent.load_guides())
    assert all(r["chars"] > 0 for r in listing["guides"])


def test_instructions_stay_short_and_point_at_the_guides() -> None:
    text = agent.instructions()
    assert len(text) < 3000
    assert "list_guides" in text and "validate_metric" in text


def test_validate_metric_answers_without_raising() -> None:
    from detectkit.mcp.knowledge import validate_metric

    good = "name: m\ninterval: 10min\nquery: select 1\ndetectors:\n  - type: mad\n"
    out = validate_metric(good)
    assert out["valid"] is True and out["name"] == "m" and out["detectors"] == ["mad"]
    bad = good + "    params: {window_size: 3}\n"
    out = validate_metric(bad)
    assert out["valid"] is False and "window_size" in out["error"]
    assert validate_metric("::: not yaml")["valid"] is False


def test_init_claude_renders_the_same_source_for_claude(tmp_path: Path) -> None:
    from detectkit.cli.commands.init_claude import run_init_claude

    run_init_claude(str(tmp_path))
    skill = (tmp_path / ".claude/skills/dtk-new-metric/SKILL.md").read_text()
    assert skill.startswith("---\nname: dtk-new-metric\ndescription: >-\n")
    assert "`.claude/rules/detectkit/metrics.md`" in skill
    assert "the **`dtk-tune`** skill" in skill and not agent.references(skill)
    rule = (tmp_path / ".claude/rules/detectkit/metrics.md").read_text()
    assert not rule.startswith("---") and not agent.references(rule)


def test_the_pipeline_does_not_import_the_agent_package() -> None:
    probe = (
        "import sys, detectkit.orchestration, detectkit.loaders; "
        "print('detectkit.agent' in sys.modules)"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert out == "False"


def test_the_landing_lists_every_guide_and_workflow() -> None:
    """The landing's "connect your agent" terminal names the topics `list_guides` serves."""
    page = Path(__file__).resolve().parents[2] / "website" / "src" / "pages" / "index.astro"
    if not page.exists():  # an sdist without the website
        pytest.skip("website/ not present")
    text = page.read_text(encoding="utf-8")

    def listed(label: str) -> set[str]:
        m = re.search(rf"'  {label}\s*', C\.cyan, true\) \+ ' ([^']+)'", text)
        assert m, label
        return {t.strip() for t in m.group(1).split("·")}

    assert listed("guides") == GUIDES
    assert listed("workflows") == WORKFLOWS

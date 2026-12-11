"""``dtk mcp`` serves the guides with or without a project (RFC 0005)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

pytest.importorskip("mcp")

from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402

from detectkit.mcp.descriptions import KNOWLEDGE_DESCRIPTIONS, TOOL_DESCRIPTIONS  # noqa: E402
from detectkit.mcp.server import build_server  # noqa: E402


def _session(server: Any, body: Any) -> Any:
    async def run() -> Any:
        async with create_connected_server_and_client_session(server._mcp_server) as c:
            return await body(c)

    return anyio.run(run)


def test_without_a_project_the_guides_work_and_data_tools_explain() -> None:
    server = build_server(None, "Could not find a detectkit project.")

    async def body(c: Any) -> dict[str, Any]:
        tools = {t.name for t in (await c.list_tools()).tools}
        data = await c.call_tool("get_metric_status", {"name": "x", "window": "7d"})
        info = await c.call_tool("get_server_info", {})
        guide = await c.call_tool("get_guide", {"topic": "workflow/setup-project"})
        resources = (await c.list_resources()).resources
        prompts = (await c.list_prompts()).prompts
        prompt = await c.get_prompt("new_metric", {"details": "orders per hour"})
        return {
            "tools": tools,
            "data": data,
            "info": json.loads(info.content[0].text),
            "guide": json.loads(guide.content[0].text),
            "resources": resources,
            "prompts": prompts,
            "prompt": prompt.messages[0].content.text,
        }

    out = _session(server, body)
    assert out["tools"] == set(TOOL_DESCRIPTIONS) | set(KNOWLEDGE_DESCRIPTIONS)
    assert out["data"].isError
    msg = out["data"].content[0].text
    assert "Could not find a detectkit project." in msg and "dtk init" in msg
    assert out["info"]["project_open"] is False and out["info"]["read_only"] is True
    assert out["guide"]["topic"] == "workflow/setup-project"
    assert len(out["resources"]) == 12
    assert str(out["resources"][0].uri).startswith("detectkit://guides/")
    assert {p.name for p in out["prompts"]} == {
        "setup_project",
        "new_metric",
        "tune_metric",
        "autotune_metric",
        "feedback",
    }
    assert out["prompt"].startswith("Follow this detectkit workflow.")
    assert out["prompt"].rstrip().endswith("The user's request: orders per hour")


def test_the_instructions_are_the_packaged_text() -> None:
    from detectkit import agent

    server = build_server(None, "x")
    assert server.instructions == agent.instructions()


def test_print_config_names_the_project_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from detectkit.cli.commands.mcp import mcp_server_config

    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)
    monkeypatch.delenv("DETECTKIT_PROJECT_DIR", raising=False)
    outside = mcp_server_config(project_dir=None, select="*", profile=None)
    entry = outside["mcpServers"]["detectkit"]
    assert Path(entry["command"]).is_absolute()
    assert entry["args"][-1] == "mcp"  # no project here: the guides only
    (tmp_path / "detectkit_project.yml").write_text("name: p\n")
    inside = mcp_server_config(project_dir=str(tmp_path), select="tag:a", profile="prod")
    args = inside["mcpServers"]["detectkit"]["args"]
    assert args[args.index("--project-dir") + 1] == str(tmp_path.resolve())
    assert args[-4:] == ["--select", "tag:a", "--profile", "prod"]

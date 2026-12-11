"""The project-free MCP tools: the detectkit guides and a metric YAML check (RFC 0005).

They need no project and no database, so they work in a ``dtk mcp`` started outside a
project, on ``dtk serve``'s ``/mcp`` and next to the data tools. Plain functions (no
``mcp`` SDK import), like :mod:`detectkit.mcp.tools`; the servers attach the shared
descriptions from :data:`detectkit.mcp.descriptions.KNOWLEDGE_DESCRIPTIONS` and
register the guides as resources and the workflows as prompts with
:func:`register_knowledge`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from detectkit import agent
from detectkit.mcp.errors import McpProjectError

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

RESOURCE_PREFIX = "detectkit://guides/"

# workflow guide → (prompt name, what its argument is for)
WORKFLOW_PROMPTS: dict[str, tuple[str, str]] = {
    "workflow/setup-project": ("setup_project", "the database and channel, if known"),
    "workflow/new-metric": ("new_metric", "what to monitor (a table, a query, a KPI)"),
    "workflow/tune": ("tune_metric", "the metric to tune and what bothers you about it"),
    "workflow/autotune": ("autotune_metric", "the metric to tune automatically"),
    "workflow/feedback": ("feedback", "the bug, feature or feedback to send upstream"),
}


def list_guides() -> dict[str, Any]:
    return agent.list_guides()


def get_guide(topic: str, section: str | None = None) -> dict[str, Any]:
    try:
        return agent.get_guide(topic, section)
    except agent.GuideNotFound as exc:
        raise McpProjectError(str(exc)) from exc


def search_guides(query: str, limit: int = 8) -> dict[str, Any]:
    try:
        return agent.search_guides(query, limit)
    except agent.GuideNotFound as exc:
        raise McpProjectError(str(exc)) from exc


def validate_metric(yaml_text: str) -> dict[str, Any]:
    """Check a metric YAML the way ``dtk ui``'s editor does, writing nothing.

    An invalid draft is an answer, not a tool error: ``valid: false`` plus the reason.
    """
    from detectkit.control.metric_files import parse_metric_text  # noqa: PLC0415

    if not isinstance(yaml_text, str) or not yaml_text.strip():
        raise McpProjectError("validate_metric needs the metric YAML text.")
    try:
        config = parse_metric_text(yaml_text)
    except ValueError as exc:
        return {"valid": False, "error": str(exc)}
    return {
        "valid": True,
        "name": config.name,
        "interval": str(config.interval),
        "detectors": [d.type for d in config.detectors],
        "alerting_blocks": len(config.alerting or []),
        "enabled": config.enabled,
        "error": None,
        "next": (
            "Write it under metrics/, then run `dtk run --select <name> --steps load,detect` "
            "and open it with `dtk tune --select <name>`."
        ),
    }


def prompt_text(topic: str, details: str = "") -> str:
    """A workflow as a prompt: its guide, then what the user asked for."""
    guide = agent.get_guide(topic)["markdown"]
    ask = details.strip()
    tail = f"\n\n---\n\nThe user's request: {ask}\n" if ask else ""
    return f"Follow this detectkit workflow.\n\n{guide}{tail}"


def register_knowledge(
    server: FastMCP,
    descriptions: dict[str, str],
    *,
    note: str = "",
    annotations: Any = None,
) -> None:
    """Add the knowledge tools, the guides as resources and the workflows as prompts."""

    @server.tool(
        name="list_guides", description=descriptions["list_guides"] + note, annotations=annotations
    )
    def list_guides_tool() -> dict[str, Any]:
        return list_guides()

    @server.tool(
        name="get_guide", description=descriptions["get_guide"] + note, annotations=annotations
    )
    def get_guide_tool(topic: str, section: str | None = None) -> dict[str, Any]:
        return get_guide(topic, section)

    @server.tool(
        name="search_guides",
        description=descriptions["search_guides"] + note,
        annotations=annotations,
    )
    def search_guides_tool(query: str, limit: int = 8) -> dict[str, Any]:
        return search_guides(query, limit)

    @server.tool(
        name="validate_metric",
        description=descriptions["validate_metric"] + note,
        annotations=annotations,
    )
    def validate_metric_tool(yaml_text: str) -> dict[str, Any]:
        return validate_metric(yaml_text)

    for guide in agent.load_guides().values():
        _add_resource(server, guide)
    for topic, (name, arg_help) in WORKFLOW_PROMPTS.items():
        _add_prompt(server, topic, name, arg_help)


def _add_resource(server: FastMCP, guide: agent.Guide) -> None:
    topic = guide.topic

    def read() -> str:
        return str(agent.get_guide(topic)["markdown"])

    server.resource(
        RESOURCE_PREFIX + topic,
        name=topic,
        description=guide.summary,
        mime_type="text/markdown",
    )(read)


def _add_prompt(server: FastMCP, topic: str, name: str, arg_help: str) -> None:
    summary = agent.load_guides()[topic].summary

    def prompt(details: str = "") -> str:
        return prompt_text(topic, details)

    prompt.__doc__ = f"{summary}\n\ndetails: {arg_help} (optional)."
    server.prompt(name=name, description=summary)(prompt)

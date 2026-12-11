"""
Implementation of ``dtk init-claude`` — **deprecated** (RFC 0005).

Agents now read the detectkit guides live from ``dtk mcp`` (``list_guides`` /
``get_guide`` / ``search_guides``), in any MCP client and always for the installed
version. This command still writes the Claude Code files below, rendered from the
same source (``detectkit/agent/``), and prints a deprecation notice; it will be
removed in a later release.

Scaffolds Claude Code context into the folder that holds detectkit project(s),
so an AI assistant can natively help the user operate detectkit — work with
metrics, detectors, alerts and the ``dtk`` CLI.

It writes three things into the target directory:

- ``CLAUDE.md`` — created if absent, otherwise a managed detectkit block is
  injected/refreshed between HTML-comment markers (existing content is kept).
- ``.claude/rules/detectkit/`` — the reference docs the assistant reads on
  demand (overview, cli, project, metrics, detectors, alerting, autotune).
- ``.claude/skills/`` — user-facing skills (``dtk-setup-project``,
  ``dtk-new-metric``, ``dtk-tune``, ``dtk-autotune``, ``dtk-feedback``).

The guides and workflows live in ``detectkit/agent/`` (only the ``CLAUDE.md``
section stays in ``detectkit/cli/assets/claude``) and ship with the package, so re-running this command after upgrading detectkit
refreshes the context to match the installed version. The operation is
idempotent: re-running with no upstream change reports everything unchanged.
"""

from __future__ import annotations

import re
import textwrap
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

import click

from detectkit import __version__, agent
from detectkit.cli._output import echo_done, echo_tree

if TYPE_CHECKING:
    # ``importlib.resources.abc`` only exists on Python 3.11+. Import it for
    # typing only (``from __future__ import annotations`` keeps annotations as
    # strings, so it is never evaluated at runtime — safe on 3.10).
    from importlib.resources.abc import Traversable

# Region in CLAUDE.md owned by this command. The BEGIN marker is intentionally
# version-less: stamping the version here made the block churn on every release
# (a no-op upgrade still rewrote the marker), pushing users to re-run for nothing.
# The block now changes only when its content actually changes, so a refresh is a
# true no-op otherwise. The regex still matches the old *versioned* markers
# (`<!-- BEGIN detectkit v0.23.2 ... -->`), so refreshing an existing file
# replaces the whole region in place rather than appending a duplicate.
_BEGIN = (
    "<!-- BEGIN detectkit (managed by `dtk init-claude` — do not edit between these markers) -->"
)
_END = "<!-- END detectkit -->"
_BLOCK_RE = re.compile(r"<!-- BEGIN detectkit.*?-->.*?<!-- END detectkit -->", re.DOTALL)

# New CLAUDE.md preamble (only used when the file does not exist yet).
_NEW_FILE_HEADER = (
    "# Project guidance for Claude\n\n"
    "This file gives Claude Code context about this workspace. Add your own\n"
    "notes anywhere outside the detectkit block below.\n"
)


def _assets_root() -> Traversable:
    """Return the packaged ``assets/claude`` directory as a Traversable.

    Uses single-argument ``joinpath`` chaining; the multi-argument form is only
    available on Python 3.12+, while detectkit supports 3.10+.
    """
    return files("detectkit.cli").joinpath("assets").joinpath("claude")


def _render_block(section_text: str) -> str:
    """Wrap the packaged CLAUDE section in the managed markers."""
    return f"{_BEGIN}\n{section_text.strip()}\n{_END}"


def _write_if_changed(target: Path, content: str) -> str:
    """Write ``content`` to ``target``; return 'created' | 'updated' | 'unchanged'."""
    if target.exists():
        if target.read_text(encoding="utf-8") == content:
            return "unchanged"
        status = "updated"
    else:
        status = "created"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return status


def _inject_claude_md(target_dir: Path, section_text: str) -> str:
    """Create or refresh the managed detectkit block in ``CLAUDE.md``.

    Returns the status of the *block* ('created' | 'updated' | 'unchanged').
    Any user content outside the markers is preserved verbatim.
    """
    claude_md = target_dir / "CLAUDE.md"
    block = _render_block(section_text)

    if not claude_md.exists():
        claude_md.write_text(f"{_NEW_FILE_HEADER}\n{block}\n", encoding="utf-8")
        return "created"

    original = claude_md.read_text(encoding="utf-8")
    if _BLOCK_RE.search(original):
        updated = _BLOCK_RE.sub(lambda _m: block, original, count=1)
        status = "updated"
    else:
        sep = "" if original.endswith("\n\n") else ("\n" if original.endswith("\n") else "\n\n")
        updated = f"{original}{sep}{block}\n"
        status = "added"

    if updated == original:
        return "unchanged"
    claude_md.write_text(updated, encoding="utf-8")
    return status


DEPRECATION = (
    "dtk init-claude is deprecated and will be removed. Agents now read the detectkit "
    "guides live from `dtk mcp`, in any MCP client and always for the installed version: "
    "`claude mcp add detectkit -- dtk mcp` (or `dtk mcp --print-config` for other clients)."
)


def claude_reference(kind: str, name: str) -> str:
    """How a ``{{guide:x}}`` / ``{{workflow:x}}`` token reads in the Claude Code files."""
    if kind == "workflow":
        return f"the **`dtk-{name}`** skill"
    return f"`.claude/rules/detectkit/{name}.md`"


def _skill_text(guide: agent.Guide) -> str:
    name = guide.topic.removeprefix(agent.WORKFLOW_PREFIX)
    description = textwrap.fill(
        guide.summary, width=78, initial_indent="  ", subsequent_indent="  "
    )
    body = agent.render(guide.body, claude_reference)
    return f"---\nname: dtk-{name}\ndescription: >-\n{description}\n---\n\n{body}"


def _write_guides(
    target_path: Path,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Render every guide to ``.claude/rules/detectkit/`` and workflow to ``.claude/skills/``."""
    rules_dir = target_path / ".claude" / "rules" / "detectkit"
    skills_dir = target_path / ".claude" / "skills"
    rules: list[tuple[str, str]] = []
    skills: list[tuple[str, str]] = []
    for guide in agent.load_guides().values():
        if guide.kind == "guide":
            name = f"{guide.topic}.md"
            text = agent.render(guide.body, claude_reference)
            rules.append((name, _write_if_changed(rules_dir / name, text)))
        else:
            rel = f"dtk-{guide.topic.removeprefix(agent.WORKFLOW_PREFIX)}/SKILL.md"
            skills.append((rel, _write_if_changed(skills_dir / rel, _skill_text(guide))))
    return rules, skills


def _summarize(results: list[tuple[str, str]]) -> str:
    counts: dict[str, int] = {}
    for _name, status in results:
        counts[status] = counts.get(status, 0) + 1
    return ", ".join(f"{n} {status}" for status, n in counts.items())


def run_init_claude(target_dir: str):
    """Generate Claude context (CLAUDE.md + .claude/rules + skills) in ``target_dir``."""
    target_path = Path(target_dir).resolve()
    target_path.mkdir(parents=True, exist_ok=True)

    assets = _assets_root()
    section_text = assets.joinpath("CLAUDE.section.md").read_text(encoding="utf-8")

    click.echo(click.style(DEPRECATION, fg="yellow"), err=True)
    click.echo(f"Target: {target_path}")
    click.echo()

    # 1) CLAUDE.md
    claude_status = _inject_claude_md(target_path, section_text)
    echo_tree("CLAUDE.md", [f"detectkit section {claude_status}"])

    # 2) .claude/rules/detectkit/ and 3) .claude/skills/, rendered from detectkit/agent
    rule_results, skill_results = _write_guides(target_path)
    echo_tree(
        ".claude/rules/detectkit/",
        [f"{name} ({status})" for name, status in rule_results],
    )
    echo_tree(
        ".claude/skills/",
        [f"{name} ({status})" for name, status in skill_results],
    )

    all_results = [("CLAUDE.md", claude_status), *rule_results, *skill_results]
    echo_done(f"Claude context ready for detectkit v{__version__} ({_summarize(all_results)}).")
    click.echo()
    click.echo("Open this folder in Claude Code and ask it to help with your metrics,")
    click.echo("or run the `dtk-new-metric` skill to scaffold one.")

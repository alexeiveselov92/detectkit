# RFC 0005 · Agent knowledge over MCP, for any agent

**Status:** Shipped v0.100.0 — phase 1 v0.98.0 ✅ 2026-12-11 · phase 2 (docs) ✅ 2026-12-12 · phase 3 (removal) v0.100.0 ✅ 2026-12-12 · **Epic:** — · **Cases:** —

## Problem

`dtk init-claude` copies about 210 KB of markdown into the user's repository: a managed
block in `CLAUDE.md`, seven reference files under `.claude/rules/detectkit/` and five
skills under `.claude/skills/`. It was the right move when it shipped. It no longer is.

1. **It goes stale by design.** The copy is frozen at the version that wrote it. After
   `pip install -U detectkit` the assistant keeps reading the old text until someone
   re-runs the command. Most people don't, so the agent confidently describes flags,
   defaults and views that moved.
2. **It is tied to one vendor.** `CLAUDE.md`, `.claude/rules/` and `.claude/skills/` are
   Claude Code's layout. A user on Codex, Cursor, Copilot, Gemini CLI or any other agent
   gets nothing, or has to copy and rename files by hand.
3. **It is a second, hand-kept copy of the docs.** Every behavior change has to be
   written three times: the dev rules, `docs/`, and these assets (the release checklist
   says so). Forgetting the third copy is easy, and nothing catches it.
4. **MCP already exists and every agent speaks it.** `dtk mcp` is a read-only MCP server
   over the project's state. MCP is the one integration that Claude Code, Codex, Cursor,
   VS Code / Copilot, Gemini CLI and the rest share. Knowledge served from it is always
   the installed version's and reaches every agent the same way. Today `dtk mcp` serves
   only data, and it refuses to start outside a project, so it can't help with the first
   step (setting a project up).

## Prior art

- **Agent instruction files.** `AGENTS.md` became the shared convention (Codex, Cursor,
  Copilot, Gemini CLI, and Claude Code since 2026-09 when a project has no `CLAUDE.md`).
  It is a file in the repo, so it has the same staleness problem; it suits a short,
  stable pointer, not a manual.
- **Agent Skills (`SKILL.md`).** An open format since 2025-12, adopted by many agents,
  but each reads it from its own folder (`.claude/skills/`, `.agents/skills/`,
  `.github/skills/`, …). Writing them is again a per-vendor file layout.
- **MCP primitives.** Tools work in every client. Prompts and resources are supported
  unevenly (VS Code yes; Cursor and Codex partly or not at all, as of 2026). Server
  `instructions` (sent at initialize) are injected by several clients, not all.
- **Libraries that ship docs to agents** (framework MCP servers that expose
  `search_docs` / `get_doc`) converged on the same shape: a small always-on summary,
  then docs fetched on demand through a tool.

What we take: **tools as the carrier** (the only primitive every client has), the same
content mirrored as resources and prompts for clients that show them, a short
`instructions` summary, and nothing written into the user's repository.

## Design

### 1. `dtk mcp` serves knowledge, and starts without a project

- **Project-less mode.** When no `detectkit_project.yml` is found (`--project-dir` →
  `$DETECTKIT_PROJECT_DIR` → cwd, as today), `dtk mcp` starts anyway instead of exiting.
  The knowledge and authoring tools work; every data tool answers one clear error:
  *"No detectkit project here. Create one with `dtk init <name>`, then restart the
  server with `--project-dir`"*. An unreachable state database degrades the same way
  (data tools error, knowledge tools work), so an agent can still help fix
  `profiles.yml`.
- **`instructions`** (sent at initialize): about 2 KB. What detectkit is, the golden
  rules (YAML + SQL, `load → detect → alert`, never edit `_dtk_*` tables by hand, the
  exit-code contract, read-only MCP), and "call `list_guides` before answering anything
  detailed". It replaces the managed `CLAUDE.md` block.
- **Knowledge tools** (read-only, no project needed):
  - `list_guides()` → every topic with a one-line summary and its size.
  - `get_guide(topic, section=None)` → the markdown; `section` returns one `##` section
    so an agent can fetch a slice of a long guide.
  - `search_guides(query, limit=8)` → matching sections (topic, heading, snippet),
    plain substring and token scoring, no index and no dependency.
- **Topics.** The current seven references (`overview`, `cli`, `project`, `metrics`,
  `detectors`, `alerting`, `autotune`) and the five workflows (`setup-project`,
  `new-metric`, `tune`, `autotune`, `feedback`) as `workflow/<name>`. A workflow is the
  step-by-step the skill holds today, written for any agent.
- **Mirrors for clients that show them** (same text, no second source):
  - resources `detectkit://guides/<topic>`;
  - prompts `setup_project`, `new_metric`, `tune_metric`, `autotune_metric`,
    `feedback` (each returns its workflow guide plus the arguments filled in), so a
    client that lists prompts shows them as slash commands.
- **Authoring help, still read-only.** `validate_metric(yaml_text)` → the same
  validation `dtk ui`'s editor uses (`control/drafts.py`: `MetricConfig` plus the deep
  detector-params check), returning the parsed config or the field and reason. Pure: it
  touches no file and no database. This lets an agent check a draft before writing it,
  without running a CLI. (Running the pipeline, tuning and writing files stay with the
  agent's own tools and the `dtk` CLI; `dtk mcp` stays read-only.)
- **`dtk serve`** gets the knowledge tools on `/mcp` too (they need no project); the
  hosted server's per-project tools are unchanged.

### 2. One source for agent knowledge

- The texts move from `detectkit/cli/assets/claude/{rules,skills}` to
  `detectkit/agent/guides/` and `detectkit/agent/workflows/`, rewritten to be
  vendor-neutral: no "Claude", no `.claude/` paths, no "skill" wording, and every
  cross-reference becomes a topic name (`get_guide("alerting")`) instead of a file path.
- The package data and `MANIFEST.in` follow the move. `detectkit/agent/` is a pure
  module (`load_guides()`, `get_guide()`, `search_guides()`) with no import from the
  pipeline and none of it from the pipeline, enforced by the existing subprocess probe.
- The three-surface contract stays (dev rules, agent guides, `docs/`), but the agent
  surface is now served live, so an update reaches users with the next `pip install -U`
  and no re-run.

### 3. Connecting an agent

No per-vendor code in the package. The docs page (`docs/guides/mcp.md`, renamed in
spirit to "Connect your AI agent") gives one snippet per client:

```bash
claude mcp add detectkit -- dtk mcp            # Claude Code
codex mcp add detectkit -- dtk mcp             # Codex CLI
```

plus the JSON for clients configured by file (`.mcp.json`, `.cursor/mcp.json`,
`.vscode/mcp.json`, Gemini CLI settings). The command is the same everywhere:
`dtk mcp` (or `dtk mcp --project-dir <path>` when the agent starts elsewhere).
`dtk mcp --print-config` prints the generic `mcpServers` JSON with the resolved
absolute path to the `dtk` executable, which helps inside virtualenvs.

The `[mcp]` extra stays an extra. `dtk mcp` without it already prints the install hint.

### 4. `dtk init-claude` is retired

- **Phase 1:** it keeps working, writes the same files from the new source, and prints
  a deprecation notice that names `dtk mcp` and the docs page.
- **Phase 3:** it is removed. Running it prints the notice and exits 2. Files it wrote
  earlier stay where they are (they are the user's), and the docs say which ones are
  safe to delete (`.claude/rules/detectkit/`, `.claude/skills/dtk-*`, the managed block
  between the `BEGIN detectkit` / `END detectkit` markers).

### Not doing

- **Writing `AGENTS.md` for the user.** It would bring back the staleness problem in a
  smaller form. If someone wants a pointer, the docs give a three-line snippet to paste.
- **Per-client installers** (`dtk mcp install --client …`). That is the vendor coupling
  this RFC removes, and each client already has its own `mcp add`.
- **Write tools in local `dtk mcp`.** Out of scope; `dtk serve --enable-writes` is the
  door for changes.

## Compatibility

- `dtk mcp` inside a project behaves exactly as today: same 15 tools, same results.
  The new tools are additions; the `instructions` text changes.
- `dtk mcp` outside a project used to exit 1; it now starts. That is the one behavior
  change, and it is the point.
- No config, table, `detector_id` or alert changes.

## Phases

- [x] **Phase 1 — knowledge over MCP** (v0.98.0). `detectkit/agent/` with the moved,
  neutralized texts; `list_guides` / `get_guide` / `search_guides` / `validate_metric`;
  resources and prompts; project-less and state-less start; the new `instructions`;
  the same knowledge tools on `dtk serve /mcp`; `dtk init-claude` reads the new source
  and prints the deprecation notice. Tests: the exact topic set, every cross-reference
  resolves to a topic, no vendor words in the texts, a size cap per guide, tools work
  with no project, the isolation probe.
- [x] **Phase 2 — docs and the site.** ✅ 2026-12-12. A "Connect your AI agent" page
  (`docs/getting-started/ai-agents.md`, under Getting Started on the site): install,
  `--print-config`, per-client snippets (`mcp add` for Claude Code and Codex; the file
  for Cursor, Gemini CLI, Claude Desktop, VS Code, Codex TOML), a first check
  (`get_server_info`), what to ask, the project-less start, an optional three-line
  `AGENTS.md` pointer, which `init-claude` files to delete, troubleshooting. The
  quickstart, installation, overview, autotuning guide, CLI reference, MCP guide and
  README point at it instead of `dtk init-claude`. The landing's `dtk init-claude`
  terminal became a "connect your agent" one (the real `--print-config` output and the
  topics `list_guides` serves; `test_agent_guides.py` checks the topic rows). The
  release checklist's third surface is the agent guides.
- [x] **Phase 3 — remove `dtk init-claude`** (v0.100.0, two releases after phase 1). The
  renderer (`cli/commands/init_claude.py`), the packaged `CLAUDE.md` section
  (`cli/assets/claude/`) and their tests are gone. The name stays as a hidden command
  that takes any old flags, prints where to go (`dtk mcp`, `--print-config`, the files
  safe to delete, the docs page) and exits 2, writing nothing. The CLI reference, the
  agent page, the MCP guide and the dev rules say it was removed.

## Open questions

1. **Guides = `docs/`?** Serving the user docs themselves would leave one source
   instead of two. Against it: the docs are long and written for people reading a site;
   the agent guides are dense and task-shaped. Proposal: keep two sources now, and let
   `search_guides` also search `docs/` later if it ships in the wheel.
2. **Should the `[mcp]` extra become a core dependency?** It would make `dtk mcp` work
   after a plain `pip install detectkit`. Cost: the `mcp` SDK and its dependencies for
   every user, including pipeline-only installs.

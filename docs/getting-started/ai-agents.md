# Connect your AI agent

detectkit works with any AI coding agent that speaks [MCP](https://modelcontextprotocol.io):
Claude Code, Codex, Cursor, VS Code / Copilot, Gemini CLI, Claude Desktop and the rest.
You connect one command, `dtk mcp`, and the agent gets:

- **The detectkit guides for the version you have installed.** Every config field,
  detector, alert rule and `dtk` command, plus step-by-step workflows: set up a project,
  write a metric, tune it, autotune it, report a bug. The agent reads them when it needs
  them, so they are never out of date. Upgrade detectkit and the agent reads the new text.
- **Your project's state, read-only.** Metric configs, loaded points, detector results,
  the alerts each period actually fired, anomaly events and labeled incidents. "Which
  metrics fired this week, and why?" becomes a question the agent can answer.
- **A validator.** `validate_metric` checks a metric YAML before the agent writes it.

Nothing is written into your repository, and the server never changes your database or
files. The agent edits YAML with its own tools and runs `dtk` commands in its terminal,
as the guides tell it to.

## 1. Install the extra

```bash
pip install "detectkit[mcp]"
```

`dtk mcp` without it prints this install hint and exits.

## 2. Add the server to your agent

The fastest way to get the exact entry is to run this in your project folder:

```bash
dtk mcp --print-config
```

It prints the server entry with the absolute path to the `dtk` you are running (the
one inside your virtualenv, if you use one) and your project folder:

```json
{
  "mcpServers": {
    "detectkit": {
      "command": "/home/you/.venv/bin/dtk",
      "args": ["mcp", "--project-dir", "/home/you/my_monitoring"]
    }
  }
}
```

Add `--select "tag:critical"` to limit which metrics the agent can see. Then add it to
your client.

**Clients with an `mcp add` command:**

```bash
claude mcp add detectkit -- dtk mcp --project-dir /abs/path/to/my_monitoring
```

```bash
codex mcp add detectkit -- dtk mcp --project-dir /abs/path/to/my_monitoring
```

**Clients configured by a file.** Paste the `mcpServers` entry above into:

| Client | File |
|---|---|
| Claude Code (shared with the team) | `.mcp.json` in the project |
| Cursor | `.cursor/mcp.json` in the project, or `~/.cursor/mcp.json` |
| Gemini CLI | `.gemini/settings.json` in the project, or `~/.gemini/settings.json` |
| Claude Desktop | `claude_desktop_config.json` (Settings → Developer → Edit Config) |

VS Code (`.vscode/mcp.json`) calls the key `servers` and names the transport:

```json
{
  "servers": {
    "detectkit": {
      "type": "stdio",
      "command": "dtk",
      "args": ["mcp", "--project-dir", "/abs/path/to/my_monitoring"]
    }
  }
}
```

Codex can also be configured in `~/.codex/config.toml`:

```toml
[mcp_servers.detectkit]
command = "dtk"
args = ["mcp", "--project-dir", "/abs/path/to/my_monitoring"]
```

Client config locations move between releases. If one of these doesn't load, check
your client's MCP docs; the command and arguments stay the same.

## 3. Check it works

Restart the agent (or reload its MCP servers) and ask:

> Which detectkit project are you connected to?

The agent calls `get_server_info` and answers with the detectkit version, the project,
its backend and how many metrics it sees. `tables_ready: false` means no `dtk run` has
finished yet: the guides work, and the project's data appears after the first run.

## 4. Ask it to do the work

| Ask | What the agent does |
|---|---|
| "Set up detectkit for our ClickHouse" | Follows the `setup-project` workflow: walks you through `profiles.yml`, the internal tables location and a first channel, then checks it with a safe run. |
| "Add a metric for daily signups from `events`" | Writes the SQL and the YAML from the `new-metric` workflow, checks it with `validate_metric`, then runs the load and detect steps to confirm the query returns data. |
| "Signups alerts too often — tune it" | Follows the `tune` workflow: reads the alert history, opens `dtk tune` for you, and explains which knob does what. |
| "Find the best detector for signups" | Runs `dtk autotune` from the `autotune` workflow and explains the result. |
| "Which metrics fired this week, and why?" | Replays the real alert history and reads the detector bands for each metric. |
| "This error looks like a detectkit bug" | Follows the `feedback` workflow: writes a redacted report and files it with your approval. |

Clients that show MCP prompts (Claude Code, VS Code) also list the workflows as slash
commands: `setup_project`, `new_metric`, `tune_metric`, `autotune_metric`, `feedback`.

### Starting with no project yet

The server also starts outside a project. Then it serves the guides only, and every data
tool answers how to create one. So you can add `dtk mcp` without `--project-dir` and ask
the agent to set detectkit up. It runs `dtk init` for you. After that, restart the server
with `--project-dir` pointing at the new folder (or re-run `dtk mcp --print-config`
inside it) so the agent sees the project's data.

## Optional: a pointer in `AGENTS.md`

Agents load the server's instructions on their own. If your repository keeps an
`AGENTS.md` (or `CLAUDE.md`) for the team, three lines keep a new teammate's agent on
track:

```markdown
## detectkit
Monitoring lives in `monitoring/` (detectkit). Use the `detectkit` MCP server:
call `list_guides` before changing metrics, and validate YAML with `validate_metric`.
```

Don't paste guide text into that file. A copy goes stale with the next upgrade.

## Moving off `dtk init-claude`

`dtk init-claude` copied the same guides into your repository as Claude Code files. The
copy went stale after every upgrade, and only Claude Code read it, so it was removed in
v0.100.0 (running it now prints a pointer here and exits `2`). The files it wrote stay
where they are. Once `dtk mcp` is connected, these are safe to delete:

- `.claude/rules/detectkit/`;
- the `.claude/skills/dtk-*` folders (`dtk-setup-project`, `dtk-new-metric`, `dtk-tune`,
  `dtk-autotune`, `dtk-feedback`);
- the block between the `<!-- BEGIN detectkit … -->` and `<!-- END detectkit -->`
  markers in `CLAUDE.md` (the rest of the file is yours).

## Troubleshooting

- **The agent says `dtk` is not found.** The client starts the server with its own
  `PATH`, which often lacks your virtualenv. Use the absolute path that
  `dtk mcp --print-config` prints.
- **"No detectkit project here."** The server didn't find `detectkit_project.yml`. Pass
  `--project-dir` (most clients start the server in a folder you don't control), or set
  `DETECTKIT_PROJECT_DIR` in the entry's `env`.
- **The data tools say the database can't be reached.** The server reads the state
  database through the same `profiles.yml` profile as `dtk run`. Check the connection
  with `dtk run --steps load --select <metric>`. The guides keep working meanwhile, so the
  agent can help fix the profile.
- **A metric you just added is missing.** The server reads the metric list when it
  starts. Restart it.

## See also

- [MCP server](../guides/mcp.md): every tool, the read-only guarantees and the session
  scope.
- [Hosted platform](../guides/hosted-platform.md): the same tools over HTTP for a team,
  behind a company MCP gateway.
- [Quickstart](quickstart.md): the same setup by hand.

---
description: Start a working session — sync, read the state, agree on the goal
---

We are starting a working session on detectkit. Reply to the author in Russian;
everything written to files is in English.

## What to do

1. **Sync both repositories.**
   - Public: `git fetch origin` and `git status -sb`. If on `main` and behind, fast-forward.
     If on another branch, say where it stands against `main`.
   - Private: `../detectkit-private`. Missing? Tell the author to clone it
     (`gh repo clone alexeiveselov92/detectkit-private` next to this checkout) and go on
     without it. Present? `git -C ../detectkit-private pull --ff-only`.
2. **Read `STATE.md`**, then `../detectkit-private/STATE.private.md`.
3. **If a workstream is active, read its RFC** in `docs/rfcs/`, only the current phase and
   its open questions.
4. **Look at the live tracker:** `gh pr list --state open`, `gh issue list --state open`,
   and the CI status of `main` (`gh run list --branch main --limit 3`).
   Note anything that contradicts `STATE.md`.
5. **As needed for the task, no more:**
   - how a subsystem works → the matching `.claude/rules/areas/*.md` file (the routing
     table at the top of `.claude/rules/architecture.md` says which);
   - how to test, extend or release → `.claude/rules/contributing.md`;
   - a past choice in doubt → **grep** `docs/context/DECISIONS.md` (and
     `../detectkit-private/DECISIONS.private.md`) by keyword; never read them whole;
   - a real case mentioned → `../detectkit-private/cases/C-NNN-*.md`.
6. If `STATE.md` has open items under "What the author needs to do" that block today's
   task, name them first.

**Do not read** `CHANGELOG.md` or `DECISIONS.md` in full, and do not study git history.

## What to return

Before writing any code, give the plan **in one paragraph**:

- what exactly we do and what the **visible** result is at the end: a merged PR, a
  release, an RFC, numbers;
- whether it touches a contract users run in production: config shape, stored tables,
  `detector_id` / `alert_config_id`, alert decisions, the MCP surface, the CLI exit codes.
  If yes, say how it stays default-off and byte-identical;
- whether real cases are involved. They are cited publicly by ID only;
- what you need from the author, and when;
- working mode: effort level, whether subagents or a workflow are needed. You propose,
  the author approves. **Never start a workflow without the author's approval.**

Wait for confirmation.

End the reply with a "Where to look" block: four to six clickable links, each with a
three-word explanation.

## Don't

- Don't estimate in person-days. Count sessions.
- Don't start code before the plan is confirmed.
- Don't start a multi-session feature without an agreed RFC in `docs/rfcs/`.

$ARGUMENTS

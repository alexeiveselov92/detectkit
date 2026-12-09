---
description: Close the session — record the state so the next session (on any machine) can pick it up
---

We are closing the session. This is the mandatory last step. The author works from
different computers, so anything not written to a repository and pushed does not exist
for the next session. Files are written in English; the summary to the author is in
Russian.

## Steps, in order

1. **Leak check: nothing company-specific in the public repo.**
   Run `../detectkit-private/scripts/check-leaks.sh .`. It checks the working-tree and
   staged changes plus untracked files against the private denylist.
   - Also read the diff yourself for real metric, project or host names, business
     numbers and data dumps.
   - Found something? Move it to `../detectkit-private/` (a case file, `environments.md`,
     `DECISIONS.private.md`), replace it here with `Case C-NNN` and a generic description,
     and tell the author.
   - The private repo is missing? Say so and do the manual read anyway.
2. **If code changed, run the gate** and report it as numbers:
   - `python3 -m pytest tests/unit -q`;
   - `ruff check detectkit` and `black --check detectkit`. This is CI's lint; local
     `pre-commit` drift is noise.
   - Renderer TS changed? Also `npm run check` and `npm run build:bundles` in `website/`,
     then commit the regenerated bundles.
3. **If behavior changed, keep all three doc surfaces true:**
   - the dev rules: the area file under `.claude/rules/areas/` that covers the code
     (never the always-loaded core `architecture.md`, unless a cross-cutting contract
     changed; each file < 40 000 characters, `wc -m`), `CLAUDE.md`;
   - the shipped assistant assets: `detectkit/cli/assets/claude/`;
   - the user docs: `docs/`. A new page goes into `website/scripts/sync-docs.mjs` and
     the `website/astro.config.mjs` sidebar.
   Add the entry to `CHANGELOG.md` under the release being prepared. It stays Keep a
   Changelog: no "date — what was done" lines.
4. **Rewrite `STATE.md` entirely.** Don't append. Ceiling: 150 lines. It holds:
   - where we are;
   - what this session did;
   - how it was verified;
   - the active workstreams;
   - the next step;
   - what the author needs to do, as instructions;
   - what not to do.
5. **Rewrite `../detectkit-private/STATE.private.md`** if anything private changed:
   prod observations, cases, gateway facts. File new real cases as `cases/C-NNN-*.md`.
6. **Keep the active RFC true:** tick finished phases (`✅ YYYY-MM-DD`), update the status
   line, edit the design where reality changed.
7. **If a decision was made**, add an entry to the bottom of `docs/context/DECISIONS.md`
   under `## YYYY-MM-DD · title`: what, why, what was rejected. If it is driven by
   internal specifics, use `../detectkit-private/DECISIONS.private.md` instead.
8. **Tracker:**
   - a PR that fixes an issue says `Closes #N`, and the issue gets a resolution comment;
   - a real bug found off to the side becomes its own well-formed issue;
   - a good in-scope improvement is just built, not ticketed.
9. **Commit** both repositories with meaningful English messages. Run the leak check
   again on the final diff.
10. **Push:**
    - the private repo always;
    - the public repo: push the branch and open or update the PR. Merging and tagging
      follow the author's word ("кати" = merge + tag after green CI).
11. **Shut down** anything started this session (`dtk ui`, `dtk tune` servers, dev
    servers, containers).

## What to return to the author (in Russian)

A short summary: what was done, what is visible, what's next. No retelling of the process.

End with a "Where to look" block: four to six clickable links to the files this session
changed or that explain what comes next, each with a three-word explanation.

$ARGUMENTS

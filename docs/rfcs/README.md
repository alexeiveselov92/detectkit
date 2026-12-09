# RFCs

One design document per feature big enough to span several sessions or to change a
contract: a config shape, a stored table, the alert decision, the MCP surface.
Small fixes don't need one; an issue is enough.

- File: `NNNN-<slug>.md`, numbered in order, never renumbered.
- Status line at the top: `Draft` → `Accepted` → `In progress (phase N)` → `Shipped vX.Y.Z`
  (or `Withdrawn`).
- **While in progress**, the RFC is a living document. `/close` ticks its phases
  (`✅ YYYY-MM-DD`) and edits it when reality changes.
- **Once shipped**, the RFC is frozen. What it established moves into
  the matching `.claude/rules/areas/` file and the user docs, and the key choices into
  `docs/context/DECISIONS.md`.
- Each phase is a separately releasable PR, **opt-in and off by default**. detectkit
  runs in production, so existing configs must behave byte-identically until a user
  turns the feature on.
- **Real cases are cited by ID only** (`Case C-003`) with a generic description and a
  synthetic series. The real details live in the private `detectkit-private/cases/`.
  Never put a real metric, project or company name here.

These files are not published to the docs site (`website/scripts/sync-docs.mjs` has an
explicit page list).

## Template

```markdown
# RFC NNNN · <title>

**Status:** Draft · **Epic:** #N · **Cases:** C-NNN, …

## Problem
What hurts today, for whom. Generic shapes of the real cases.

## Prior art
How commercial / OSS tools do it; what we take, what we don't.

## Design
Config surface (YAML), where it runs in the pipeline, storage, rendering
(alerts / report / dtk ui / MCP), detector_id / alert_config_id impact,
backward compatibility (default off ⇒ byte-identical).

## Alternatives considered

## Open questions

## Phases
- [ ] Phase 1 — … (vX.Y.0)
- [ ] Phase 2 — …
```

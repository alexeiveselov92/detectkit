# detectkit — contributor & AI-assistant guide

**detectkit** is a Python library + CLI (`dtk`) for monitoring time-series
metrics with anomaly detection and multi-channel alerting. It is dbt-like:
metrics are YAML + SQL run through a `load → detect → alert` pipeline.
numpy-first (no pandas in core logic), ClickHouse / PostgreSQL / MySQL / MariaDB / DuckDB / SQLite backends + Snowflake / BigQuery / Trino (source-only hybrid sources), Python 3.10+.

> **Using detectkit, not hacking on it?** See the [README](README.md), the
> [docs](docs/), and `dtk mcp` (which serves the detectkit guides to the agent in
> *your own* project — see `docs/getting-started/ai-agents.md`).

## Working context lives in `.claude/rules/`

The detailed dev context is kept as focused rules (the single source — also
rendered on the docs site under **For developers**). Read the relevant one:

| If you're working on… | Read |
|---|---|
| Pipeline, module map, cross-cutting contracts, design decisions, **which area file holds what** | [.claude/rules/architecture.md](.claude/rules/architecture.md) (always loaded) |
| One subsystem: database, detection + autotune, alerting, tuning, reports + UI, platform, lineage | `.claude/rules/areas/*.md` — loaded when you open a matching path; open it yourself before coding if you haven't |
| Dev setup, running tests, lint/format/types, conventions, adding a detector or channel, release checklist | [.claude/rules/contributing.md](.claude/rules/contributing.md) |

## Session cycle & where context lives

Commands: **`/start`** at the beginning of a session and **`/close`** at the end. Without
`/start`, read `STATE.md` yourself before any work.

| Kind | Files | Rule |
|---|---|---|
| **Rewritten state** | [STATE.md](STATE.md) | One screen about the present: where we are, active workstreams, the next step, what the author must do. `/close` rewrites it entirely; never append. 150 lines max. |
| **Additive, made for grep** | [docs/context/DECISIONS.md](docs/context/DECISIONS.md) (newest at the bottom, `## YYYY-MM-DD · title`), `CHANGELOG.md` (Keep a Changelog), GitHub issues | Only grow. Never read in full: grep by keyword. |
| **Living design** | [docs/rfcs/](docs/rfcs/README.md), one per multi-session feature | Edited while in progress, frozen once shipped. The outcome then moves into the matching `.claude/rules/areas/` file and `docs/`. |
| **Living reference** | `.claude/rules/**/*.md`, `docs/`, this file | Kept true and edited in place. |
| **Private** | `../detectkit-private/` (a private GitHub repo cloned next to this one) | Real production cases (`cases/C-NNN-*.md`), environments, `STATE.private.md`, `DECISIONS.private.md`, the leak denylist. |

**No company specifics in this repo. It is public.** Real production cases are welcome
and important to the work, but they are filed in `../detectkit-private/cases/`. Here
they appear only as `Case C-NNN` with a generic description and a **synthetic** series
of the same shape. This applies to RFCs, tests, fixtures, CHANGELOG, issues, PR bodies
and commit messages. Never write a real metric, project, host or company name, business
numbers, or a data dump. `/close` runs `../detectkit-private/scripts/check-leaks.sh`.

**No context outside the repositories.** Decisions, plans, state and findings are
written to files here or in the private repo and pushed. Assistant memory is
machine-local, so it holds only machine-specific setup.

## Working with the author

- The author writes in Russian. Reply in Russian. Everything written to the repos is
  in English.
- **"кати" / "ship it"** means all the way to prod: push, open the PR, wait for green CI,
  merge, then push the `vX.Y.Z` tag (the tag push *is* the PyPI release). Don't ask again
  at the merge or the tag. The only gate is green CI before the tag, because `publish.yml`
  has no test gate and a bad version can't be re-uploaded.
- Delegate mechanical work (recon sweeps, well-specified leaf code, docs, verifiers) to
  subagents on lower-power models. Keep design, contracts, integration and final review
  at the session model. Workflows need the author's approval, and fan-out verifiers must
  not run on the session model.
- Every session ends with something visible: a merged PR, a release, an RFC, numbers.

## Dev gotchas

- **CI is the gate, not local `pre-commit`.** CI runs `pytest -m "not integration"`,
  `ruff check detectkit`, `black --check detectkit` and a non-blocking `mypy`, all scoped
  to `detectkit/`. The local pre-commit pins are stale: ruff `UP038`/`E721`, black churn
  on `tests/`, and mypy crashes on numpy stubs. Don't chase that noise or let its
  auto-fixes sweep unrelated files.
- **`website/src/content/docs/` is generated** by `website/scripts/sync-docs.mjs` and
  gitignored. Edit `docs/`, `.claude/rules/` and `CHANGELOG.md` instead. A **new docs
  page** must be registered in both the `sync-docs.mjs` page list **and** the
  `website/astro.config.mjs` sidebar, or it silently never publishes. Files outside that
  list (`STATE.md`, `docs/context/`, `docs/rfcs/`) are not published.
- **Release = push the `vX.Y.Z` tag** on synced `main` after green CI. Merging a version
  bump publishes nothing. Verify with `curl -s https://pypi.org/pypi/detectkit/json`.

## Quick reference

- **Tests:** `python3 -m pytest tests/unit` — **lint/format/types:** `pre-commit run --all-files`
- `__version__` lives in `detectkit/__init__.py`; **`CHANGELOG.md` is authoritative** for behavior changes.
- **Automation contract:** `dtk run`/`autotune`/`clean` exit non-zero on failure
  (0 success / 1 failure — including a selector matching nothing / 2 usage error);
  a metric-level **`enabled: false`** skips the whole pipeline for that metric
  (`dtk run` **and** `dtk autotune`; gate in the runner, not in discovery — so
  `tune`/`ui`/`mcp` still open it and `clean --orphaned-metrics` still sees it as
  defined) — visible as an `echo_noop` line + a `skipped` `--json` entry, never
  non-zero exit;
  `dtk run --json` emits one machine-readable summary on stdout (`schema_version: 1`,
  human logs move to stderr) — schedulers/CI gate on these. The generic webhook
  channel takes `format: attachments|json|alertmanager` (versioned event schema /
  Alertmanager receiver payload v4 whose trigger↔resolve fingerprints pair —
  direction is an annotation, never a label) plus an HMAC-SHA256 `secret`
  (`X-Detectkit-Signature-256` over the raw body). **MariaDB** is a first-class
  backend through the MySQL manager (vendor sniff at connect → `VALUES()` upsert
  fallback; `type: mariadb` profile alias; in the integration test matrix).
- **Per-feature summary** (channels, platform, MCP, lineage, backends, tuning, UI,
  OSI) lives in [.claude/rules/areas/features.md](.claude/rules/areas/features.md);
  the detail per subsystem is in the matching `.claude/rules/areas/` file.
- User-facing docs are in `docs/`. The agent guides that `dtk mcp` serves live in
  `detectkit/agent/` (RFC 0005; `dtk init-claude` was removed in v0.100.0) — **keep both in sync on every release** (see the contributing rule's
  release checklist).
- Keep the library **detector-agnostic** (new statistical detectors reuse
  `WindowedStatDetector`; the prediction-based `autoreg` is the one documented
  exception — its own `BaseDetector` subclass) and use the **generic** database
  manager (`insert_batch(table_name=...)`, never hardcoded per-table logic).
  Seasonality has two template modes. `multiplier` is the default. `baseline`
  (`_baseline.py`, RFC 0003) is a level plus additive same-key profiles over
  `seasonality_lookback`, with stats on residuals; it is added together with
  `transform: log|sqrt`. Both are opt-in and change no existing `detector_id`.
  Never add a separate "seasonal" detector type.

Repo: https://github.com/alexeiveselov92/detectkit

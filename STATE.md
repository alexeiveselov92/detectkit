# State — 29 November 2026

Rewritten entirely by `/close` at the end of every session. Never appended. 150 lines max.
One screen about the present. History lives in `CHANGELOG.md`, git and the issue tracker,
and decisions live in `docs/context/DECISIONS.md`. The private half of this file is
`../detectkit-private/STATE.private.md`.

## Where we are

- **Released: v0.68.0** on PyPI and as the image `ghcr.io/alexeiveselov92/detectkit:0.68.0`,
  tagged on a green `main`. The docs site deployed again: its deploy had been broken since
  #167 by a root `.dockerignore`, fixed in #179.
- Everything new is **opt-in**. Existing configs keep every `detector_id` and
  `alert_config_id`. This was verified against two real production projects (57 detectors,
  47 alert configs, identical ids) and on real series (122 514 points, 0 band or flag
  mismatches against 0.66.5).

## What this session shipped (PRs #165–#179)

- **RFC 0001 · hosted control plane, phases 1–3.**
  - `detectkit/control/` is the one seam behind `dtk ui` and `dtk mcp`.
  - `dtk serve`: stateless MCP over HTTP for several projects, bearer + identity header,
    bounded calls, `/health`, an image.
  - `--enable-writes`:
    - pipeline jobs persisted in `_dtk_jobs`, an audit log, cumulative roles, two-step
      tokens;
    - **config changes as PRs** (`--config-writes pr|local`, a bot PAT, GitHub REST only);
    - alert suppression as a comment-preserving edit, incident labels as versioned files;
    - **advisory autotune** jobs whose result becomes a proposal.
- **RFC 0003 · autotune v2, built for metrics without labels, phases 0–3.**
  - **The audit** (`benchmarks/autotune_audit.py`): the old engine caught 8 % of
    incidents and picked the right seasonal keys on 4 of 30 series. Its window is capped
    by the CV budget below what any seasonal group needs (Case C-002).
  - **`seasonality_mode: baseline` + `transform`** in the windowed template, in Python
    and the tune cockpit's TS port. It has golden parity, incremental parity, and
    unchanged defaults.
  - **`dtk autotune --engine profile`:** label-free key selection → `mad` baseline or
    `autoreg` → a threshold calibrated to an *excess*-alert budget. It reached 0.91 F1
    on the audit set (the old engine: 0.14). On real production metrics it kept the
    hand-chosen key and picked 3–4σ.
- **A label-free headline in `dtk ui` and the MCP status tools.** Each metric gets a
  `health` status (alerting / noisy / stale / ok / quiet), plus alerts a week, time in
  alert and longest quiet. It comes from the replay's new opt-in `track_resolution`.
- **Decision:** stakeholders reach results through detectkit's read-only tool set behind
  the gateway, analysts get read + write, and nothing is exported to the warehouse
  backend (DECISIONS 2026-11-29).

## How it was verified

- 1722 unit tests and CI green on every PR; `npm run check` (19 golden parity cases) and
  bundles checked by CI.
- **Live smokes:**
  - `dtk serve` on PostgreSQL in Docker (writes, roles, two-step clean);
  - headless renders of the tune cockpit (baseline mode) and of `dtk ui` (five demo
    states, desktop + 390 px);
  - both Docker images built locally;
  - PyPI shows 0.68.0.
- **Not verified:** `pr` mode against a real GitHub repo (only against a fake GitHub API).

## Active workstreams

| Workstream | Status | Where |
|---|---|---|
| RFC 0001 phase 4 · the web on the platform: `/api/v1`, multi-project `dtk ui` frontend, proposals in the editor, audit view, tune under `/tune/…`, browser identity, seamless refresh | Next | `docs/rfcs/0001-hosted-control-plane.md` |
| RFC 0003 phase 4 · make `--engine profile` the default | Waits for evidence from real use | `docs/rfcs/0003-autotune-v2-profiles.md` |
| RFC 0002 · anomaly correlation and clustering (tags scope which metrics join; built on the label-free per-metric anomalies) | Not written yet | `docs/rfcs/` |
| A one-off `_dtk_*` state copy ClickHouse → PostgreSQL, to move a project's state without reloading or re-alerting | Not started; needed before moving prod state | — |
| DB wave 2: Trino (#144), then decide Databricks | Paused | issue #144 |

## The next step

1. Choose between **RFC 0001 phase 4** (the platform's web) and **RFC 0002**
   (clustering). The author leaned toward the web first.
2. Before deploying `dtk serve` for real: build the state-copy tool (ClickHouse →
   PostgreSQL), then exercise `pr` mode against a real repository with the bot token.

## Open issues

- #160 Per-alerting-block detector scoping (`alerting[].detectors`).
- #152 `dtk init` scaffolds an unrunnable example (no DuckDB option).
- #144 Trino as a source-only hybrid backend.
- #133 SQLite as a WAL state store.

## What the author needs to do

1. **Pin detectkit in prod.** The deployment's requirements use an unpinned
   `detectkit[all-db]`, so the next image build pulls 0.68.0 by itself. It is safe by
   every check above, but pin the version (`detectkit[all-db]==0.68.0`) so upgrades happen
   when you choose.
2. **Try the new engine on a real metric:**
   `dtk autotune --select <metric> --engine profile --dry-run`. Then compare its tuned
   config in `dtk tune`. Real use is the evidence RFC 0003 phase 4 waits for.
3. For the gateway deployment: a bot account + fine-grained PAT for the config repo
   (Contents + Pull requests read/write) and a small PostgreSQL for state.
4. When convenient, run the MotherDuck smoke once:
   `MOTHERDUCK_TOKEN=... pytest tests/integration/test_motherduck.py`.

## What not to do

- **Nothing company-specific in this repo.** Real cases go to `../detectkit-private/`;
  here only `Case C-NNN` plus a synthetic shape. `/close` runs the leak check.
- Don't add a root `.dockerignore`. It silently strips the docs-site build context; the
  image's ignore file is `Dockerfile.dockerignore`.
- Don't switch the default autotune engine before real use agrees (RFC 0003 phase 4).
- Don't add a separate "seasonal" detector type. Baseline is a template mode.
- Don't make `dtk mcp` / `dtk serve` writable by default, and don't tag before CI on
  `main` is green (`publish.yml` has no test gate).
- Don't edit `website/src/content/docs/` (generated) or chase local `pre-commit` drift.

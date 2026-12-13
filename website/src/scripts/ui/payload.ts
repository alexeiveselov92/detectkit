// Contract for the `dtk ui` project-level cockpit.
//
// Two payload families:
//  - the BOOT payload (window.__DTK_UI_PAYLOAD__), baked by detectkit/ui/html.py
//    from the static metric list at server start;
//  - the live JSON contracts served by detectkit/ui/server.py's /api/* routes,
//    fetched by this renderer at runtime (never baked).
//
// Keep this file and detectkit/control/queries.py + overview.py in lockstep — same
// keys, same units. All timestamps are integer ms-epoch (UTC) unless noted.

// ----------------------------------------------------------------------------
// Boot payload
// ----------------------------------------------------------------------------

/** One "Watched by" sentence: the words for anyone, the config keys under them. */
export interface WatchLine {
  key: string;
  text: string;
  cfg: string;
}
/** How a metric is watched (`control/describe.py`): the column label and its lines. */
export interface WatchSummary {
  short: string;
  lines: WatchLine[];
}
export interface BootMetric {
  name: string;
  dir: string;
  file: string;
  tags: string[];
  interval_seconds: number;
  enabled: boolean;
  /** newer servers (v0.99): the YAML `description`, the lineage measure, the describer */
  description?: string | null;
  measure?: string | null;
  watch?: WatchSummary;
}

/** One archived file under `metrics/.history/<m>/` or `incidents/<m>/`. */
export interface HistoryFileEntry {
  file: string;
  name: string;
  kind: 'version' | 'deleted';
  modified_at: string | null;
  bytes: number;
}
export interface AutotuneRunEntry {
  run_id: string | null;
  created_at: string | null;
  status: string | null;
  mode: string | null;
  scoring_metric: string | null;
  score: number | null;
  chosen_detector_type: string | null;
  chosen_detector_params: Record<string, unknown> | null;
  error_message: string | null;
}
/** The metric page's History tab (`metric_history`). */
export interface MetricHistoryResponse {
  metric: string;
  versions: HistoryFileEntry[];
  labels: HistoryFileEntry[];
  autotune: AutotuneRunEntry[];
  last_run: string | null;
}
export interface HistoryFileText {
  metric: string;
  file: string;
  text: string;
}

/** The incident page's chart (`event_deviation`): each member's gap from expected. */
export interface DeviationMember {
  metric: string;
  role: string;
  kind: 'anomaly' | 'no_data';
  start: string;
  end: string;
  deviation: number | null;
  interval_seconds: number;
  /** [ms, (value − expected) / |expected| | null] */
  points: Array<[number, number | null]>;
}
export interface DeviationResponse {
  id: string;
  from: string;
  to: string;
  start: string;
  end: string;
  open: boolean;
  members: DeviationMember[];
  /** ms instants an alert went out for a member */
  alerts: number[];
}

export type WindowPreset = '24h' | '7d' | '30d' | '90d' | 'all';

/** One profiles.yml alert channel, name + type only — never its config (webhook URLs/tokens are secrets). */
export interface FormMetaChannel {
  name: string;
  type: string;
}

/** Metric-builder seed data resolved from profiles.yml, baked into the boot payload. */
export interface FormMeta {
  channels: FormMetaChannel[];
  profiles: string[];
  default_profile: string | null;
}

/**
 * Set only when `dtk serve` serves this page (RFC 0001 phase 4b): the page then
 * reads `/api/v1` instead of the local `dtk ui` routes and is read-only — no
 * pipeline panel, jobs, editor, tune or clean. Absent under `dtk ui`.
 */
export interface PlatformBoot {
  /** Every project this server holds, for the header's project switcher. */
  projects: string[];
  /** This project's `/api/v1` root, URL-encoded (e.g. `/api/v1/projects/monitoring`). */
  api_base: string;
  /** Where project pages live; a project's page is `ui_base + encodeURIComponent(name)`. */
  ui_base: string;
  /** The server caches the overview (`--overview-refresh`): read it from `…/overview`. */
  overview?: boolean;
  /** `--enable-writes`: the viewer's role (`null` = no identity) and the config-change mode. */
  writes?: { role: string | null; config_writes: string | null };
  /** Where the tune cockpit lives: `tune_base + project + '/' + metric` (RFC 0001 4d). */
  tune_base?: string;
}

/** `GET …/overview` — the cached status rows, all of them or those changed after `since`. */
export interface OverviewSnapshot {
  window: string;
  cursor: number;
  /** `true` when `rows`/`errors` cover every computed metric, not just the changes. */
  full: boolean;
  rows: OverviewMetric[];
  errors: Record<string, string>;
  pending: string[];
  complete: boolean;
  metrics: number;
  refresh_seconds: number;
}

export interface BootPayload {
  project: string;
  platform?: PlatformBoot;
  initial_window: string;
  version: string;
  metrics: BootMetric[];
  generated_at: number;
  /** Older servers/tests may omit this — callers should fall back to `{channels:[],profiles:[],default_profile:null}`. */
  form_meta?: FormMeta;
}

// ----------------------------------------------------------------------------
// Overview (GET /api/overview?window=P)
// ----------------------------------------------------------------------------

export interface AlertRuleSummary {
  configs: number;
  enabled: number;
  min_detectors: number;
  direction: string;
  consecutive: number;
}

export interface AlertsSummary {
  anomaly: number;
  recovery: number;
  no_data: number;
  per_day: number | null;
  /** anomaly alerts a week over the window (older servers omit it). */
  per_week?: number | null;
  /** an anomaly alert is still open at the window's end — the "failing test". */
  open?: boolean;
  last_ts: number | null;
}

/** Label-free per-metric status (control/health.py), in precedence order. */
export type HealthStatus =
  | 'disabled'
  | 'error'
  | 'no_data'
  | 'stale'
  | 'alerting'
  | 'noisy'
  | 'quiet'
  | 'ok';

export interface Health {
  status: HealthStatus;
  reason: string;
}

export interface QualitySummary {
  incidents: number;
  incidents_in_window: number;
  caught: number;
  recall: number | null;
  false_alerts: number;
  fdr: number | null;
  reviewed: number;
  reviewed_valid: number;
  reviewed_false: number;
  labels_file: string;
}

export interface OverviewMetric {
  name: string;
  dir: string;
  file: string;
  tags: string[];
  enabled: boolean;
  interval_seconds: number;
  /**
   * Resolved data-maturity delay (`loading_delay`, metric → project → 0),
   * seconds. The loader intentionally holds the newest interval back this
   * long, so freshness math nets it out of `lag_seconds` — otherwise a
   * delayed metric would read as perpetually stale. Older servers may omit
   * it; treat as 0.
   */
  loading_delay_seconds?: number;
  detectors: string[];
  alert_rule: AlertRuleSummary | null;
  last_point: number | null;
  first_point_in_window: number | null;
  lag_seconds: number | null;
  locked: boolean;
  points: number;
  flagged: number;
  anomaly_rate: number | null;
  /**
   * Superseded detector generations still stored in `_dtk_detections` for
   * this metric (stored detector_ids the CURRENT config no longer produces —
   * every retune/autotune leaves the old generation's rows behind). `null`
   * when unknown (older server, no datapoints yet, or a config whose ids
   * can't be derived). The detail overlay's "Clean stale" action prunes them.
   */
  stale_detectors?: number | null;
  alerts: AlertsSummary;
  /** share of the window inside an anomaly alert (fire → recovery / window end). */
  time_in_alert?: number | null;
  /** longest stretch with no anomaly alert, in days (window edges included). */
  longest_quiet_days?: number | null;
  /** the headline, label-free status; older servers omit it. */
  health?: Health;
  quality: QualitySummary | null;
  budget: number;
  /** [ms, mean value | null], at most ~160 buckets, ascending by time */
  spark: Array<[number, number | null]>;
  /** anomalous timestamps (ms), union across detectors, capped ~400 */
  spark_anoms: number[];
  error: string | null;
  /**
   * Client-only: never sent by the server. Set while the cockpit is still
   * waiting on this metric's `GET /api/stats/<name>` fetch (the row is a
   * boot-metadata-only placeholder — see `ui.ts`'s `buildPendingRow`) and
   * cleared once the real row lands (success or per-metric error).
   */
  pending?: boolean;
  /**
   * Client-only: the row still shows the previous read while a new one loads (a range
   * change, a refresh). Drawn dimmed, never blanked; cleared when the new row lands.
   */
  refreshing?: boolean;
}

export interface OverviewWindow {
  preset: string;
  days: number | null;
}

export interface OverviewPayload {
  project: string;
  window: OverviewWindow;
  generated_at: number;
  now: number;
  metrics: OverviewMetric[];
}

// ----------------------------------------------------------------------------
// Jobs
// ----------------------------------------------------------------------------

export type JobKind = 'run' | 'autotune' | 'unlock' | 'clean' | 'tune';
export type JobStatus = 'running' | 'done' | 'failed' | 'stopped';

/** Job metadata without the (potentially large) line buffer. */
export interface JobSnapshot {
  id: string;
  kind: JobKind;
  label: string;
  status: JobStatus;
  returncode: number | null;
  url: string | null;
  started_at: number;
  finished_at: number | null;
}

export interface JobsListResponse {
  jobs: JobSnapshot[];
}

/** GET /api/job/<id>?offset=N response: a page of lines from `offset` on. */
export interface JobDetail {
  id: string;
  kind: JobKind;
  label: string;
  status: JobStatus;
  returncode: number | null;
  url: string | null;
  next_offset: number;
  lines: string[];
}

// ----------------------------------------------------------------------------
// Job-spawning requests
// ----------------------------------------------------------------------------

export type PipelineStep = 'load' | 'detect' | 'alert';

export interface RunRequest {
  select: string;
  steps: PipelineStep[];
  from: string | null;
  to: string | null;
  full_refresh: boolean;
  force: boolean;
}

export interface AutotuneRequest {
  select: string;
  from: string | null;
  to: string | null;
}

export interface UnlockRequest {
  select: string;
}

export interface TuneRequest {
  metric: string;
}

/** POST /api/clean body — per-metric by design (the button lives on the metric detail). */
export interface CleanRequest {
  metric: string;
}

/** One superseded detector generation `dtk clean` would prune. */
export interface CleanStaleDetector {
  detector_id: string;
  rows: number;
}

/**
 * GET /api/clean-preview/<name> response: what `dtk clean --select <name>`
 * would delete (its dry-run, as JSON) — the confirm step's exact counts.
 */
export interface CleanPreviewResponse {
  name: string;
  stale_detectors: CleanStaleDetector[];
  stale_alert_states: string[];
  configured_detectors: number;
  warnings: string[];
}

export interface JobIdResponse {
  job_id: string;
}

export interface TuneResponse {
  job_id: string;
  url: string;
}

export interface OkResponse {
  ok: boolean;
}

// ----------------------------------------------------------------------------
// Metric CRUD (GET /api/metrics, /api/metric-source/<name>; POST
// /api/metric-create, /api/metric/<name>/update, /api/metric/<name>/delete)
// ----------------------------------------------------------------------------

/** GET /api/metrics response: the refreshed session metric list (same shape as the boot payload's `metrics`). */
export interface MetricsListResponse {
  metrics: BootMetric[];
}

/** GET /api/metric-source/<name> response: the raw YAML text behind one metric's file, for the editor. */
export interface MetricSourceResponse {
  name: string;
  dir: string;
  file: string;
  text: string;
  /** Optimistic-concurrency token: echo it back on update so a stale editor can't clobber a newer save. */
  digest: string;
  /** The parsed mapping (Builder seed) when `text` validates on the server; `null` when it doesn't. */
  data?: Record<string, unknown> | null;
  /** Why `data` is null — shown as a tooltip on the disabled Builder tab. `null` when `text` validates. */
  parse_error?: string | null;
  /** The SQL a `query_file` points at (inside the project), for the read-only form. */
  query_file_text?: string | null;
}

/** POST /api/metric-create body. */
export interface MetricCreateRequest {
  text: string;
  folder?: string;
}

/** POST /api/metric/<name>/update body. */
export interface MetricUpdateRequest {
  text: string;
  /** The `digest` from the metric-source response this editor was opened with. */
  digest?: string;
}

/**
 * Response shared by create/update/delete. Fields not sent by a given route
 * (e.g. `file` on update/delete, `renamed_from`/`archived`/`note` on create)
 * are simply absent — every caller only reads the fields its own route sends.
 */
export interface MetricMutationResponse {
  name: string;
  file?: string;
  renamed_from?: string | null;
  archived?: string | null;
  note?: string | null;
  metrics: BootMetric[];
  /** On the platform in `pr` mode: the pull request that carries the change (nothing is live yet). */
  pull_request?: string | null;
}

// ----------------------------------------------------------------------------
// Metric text parsing (POST /api/metric-parse) — the Builder form's "does this
// YAML validate" seam, shared by the YAML->Builder tab switch and the
// debounced live-validation chip.
// ----------------------------------------------------------------------------

/** POST /api/metric-parse response: the raw parsed mapping behind a metric YAML text that validated. */
export interface MetricParseResponse {
  name: string;
  data: Record<string, unknown>;
}

// ----------------------------------------------------------------------------
// OSI (Open Semantic Interchange) interop (POST /api/osi-inspect, /api/osi-import)
// — an isolated, additive bridge; see detectkit/semantic/.
// ----------------------------------------------------------------------------

/** One OSI semantic model found in a pasted document, summarized for the picker. */
export interface OsiInspectModel {
  name: string;
  metrics: string[];
  datasets: string[];
}

/** POST /api/osi-inspect response. */
export interface OsiInspectResponse {
  models: OsiInspectModel[];
}

/** POST /api/osi-import body. */
export interface OsiImportRequest {
  text: string;
  metric: string;
  interval: string;
  target: 'clickhouse' | 'cube';
  dataset?: string;
  time_field?: string;
  where?: string;
  cube?: string;
  cube_measure?: string;
  time_dimension?: string;
  seasonality?: string[];
  detector?: string;
}

/** POST /api/osi-import response: a compiled native-metric scaffold ready to seed the Builder form. */
export interface OsiImportResponse {
  name: string;
  body: Record<string, unknown>;
  sql: string;
  fingerprint: string;
  target: string;
  warnings: string[];
}

// ----------------------------------------------------------------------------
// Renderer global entry
// ----------------------------------------------------------------------------

export interface DtkUiGlobal {
  render(payload: BootPayload, mount: HTMLElement): void;
}

// ----------------------------------------------------------------------------
// Anomaly events across metrics (RFC 0002) — GET /api/events (dtk ui) and
// /api/v1/projects/<p>/events (dtk serve). One ISO-8601 contract for both
// doors (the MCP tools' shape), so no ms-epoch adapter is needed here.
// ----------------------------------------------------------------------------

export interface EventMemberBrief {
  metric: string;
  /** "headline" | "slice" | "total" | "parent" | "sibling" | "ratio" | "part" | "same_source" | … */
  role: string;
  kind: 'anomaly' | 'no_data';
  alerted: boolean;
  /** "up" | "down" | "mixed" | null (newer servers) */
  direction?: string | null;
  /** median (value − band center) / |center| over the streak (newer servers) */
  deviation?: number | null;
}

export interface EventSummary {
  id: string;
  start: string;
  end: string;
  open: boolean;
  headline: string;
  metric_count: number;
  alerted: boolean;
  members: EventMemberBrief[];
  /** metrics anomalous at the same time with no structural link (never merged) */
  also_anomalous: string[];
  /** ids of the alert groups this event was delivered as (RFC 0002 phase 4c); absent = none */
  alert_groups?: string[];
}

export interface EventsListResponse {
  window: string;
  metrics_scanned: number;
  events_total: number;
  /** blips left out because no member alerted (newer servers; 0 with include_unalerted) */
  unalerted_hidden?: number;
  returned: number;
  events: EventSummary[];
}

export interface EventMember extends EventMemberBrief {
  start: string;
  end: string;
  points: number;
  open: boolean;
  /** a slice's share of the headline total's deviation */
  share_of_headline_deviation?: number | null;
}

export interface EventEdge {
  a: string;
  b: string;
  reason: 'lineage' | 'same_source' | 'co_anomaly' | string;
  measure?: string;
  tables?: string[];
  /** co_anomaly: the learned link's direction and evidence (`dtk correlate`) */
  from?: string;
  to?: string;
  share?: number;
  lift?: number;
  lag_seconds?: number | null;
}

export interface EventNeighbour {
  metric: string;
  kind: string;
  start: string;
  end: string;
  event: string | null;
}

export interface EventDetail {
  window: string;
  id: string;
  start: string;
  end: string;
  open: boolean;
  headline: string;
  metric_count: number;
  alerted: boolean;
  members: EventMember[];
  edges: EventEdge[];
  also_anomalous: EventNeighbour[];
  alert_groups?: string[];
}

// ---- the metric map and alert groups (RFC 0002 web views) -------------------

/** One lineage family: a measure's total, its slices (coarse → fine) and the ratios on it. */
export interface RelationsFamily {
  measure: string;
  total: string | null;
  members: { metric: string; slice: Record<string, string> }[];
  ratios: { metric: string; role: string }[];
}

export interface RelationsLearned {
  metric: string;
  linked_metric: string;
  share: number | null;
  lift: number | null;
  episodes: number;
  co_episodes: number;
  lag_seconds: number | null;
  learned_at: string | null;
}

export interface RelationsDerived {
  larger: string;
  smaller: string;
  role: 'contained' | 'moves_together' | string;
  reasons: string[];
  points: number;
  contained: number | null;
  share: number | null;
  share_spread: number | null;
  residual_corr: number | null;
}

/** `GET …/relations`: how every metric of the project relates (the Families view). */
export interface RelationsResponse {
  metrics: number;
  families: RelationsFamily[];
  unattached: string[];
  same_source: { table: string; metrics: string[] }[];
  shared_tables: string[];
  learned: RelationsLearned[];
  /** whether learned links also merge events (`correlation.learned_links`) */
  learned_links_used: boolean;
  /** whether `correlation.alert_grouping` folds a family's alerts into one message (newer servers) */
  alert_grouping?: boolean;
  /** `null` until asked for (`derived=true`): the 30-day "looks derived" lint */
  looks_derived: RelationsDerived[] | null;
  independent: string[][];
}

/** `GET …/related/<metric>` (`get_related_metrics`). */
export interface RelatedResponse {
  metric: string;
  lineage: Record<string, unknown> | null;
  structural: { metric: string; relation: string; measure?: string; slice?: Record<string, string>; role?: string }[];
  sources: string[] | null;
  sources_error: string | null;
  shared_tables: string[];
  same_source: { metric: string; tables: string[] }[];
  learned: { metric: string; direction: 'in' | 'out'; share: number | null; lift: number | null; co_episodes: number; episodes: number }[];
  looks_derived: { metric: string; role: 'part' | 'whole' | 'moves_together' | string }[];
  scope_metrics: number;
}

export interface AlertGroupMember {
  metric: string;
  first_alert: string | null;
  last_alert: string | null;
  recovered_at: string | null;
  recovered: boolean;
}

export interface AlertGroup {
  group_id: string;
  family: string;
  channel: string;
  lead_metric: string;
  status: 'open' | 'closed' | string;
  opened_at: string | null;
  last_activity_at: string | null;
  closed_at: string | null;
  duration_seconds: number | null;
  member_count: number;
  still_anomalous: number;
  members: AlertGroupMember[];
  members_out_of_scope: number;
}

export interface AlertGroupsResponse {
  window: string;
  status: string | null;
  groups_total: number;
  returned: number;
  open: number;
  groups: AlertGroup[];
}

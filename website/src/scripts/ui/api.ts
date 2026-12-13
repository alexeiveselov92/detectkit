// Thin fetch layer for the `dtk ui` cockpit's localhost server — and, when
// `dtk serve` serves the same page (RFC 0001 phase 4b), for its read-only
// `/api/v1` (see `usePlatformApi`).
//
// Every route is token-guarded (GET and POST), so the token read from
// location.search rides on every request as a `?token=` query param. Errors
// come back as plain-text bodies (never in the HTTP status line — the server
// mirrors dtk tune's `_reply_error`), so failures surface the server's exact
// message text via `Error.message` for the caller to toast.

import type { AuditResponse } from './audit';
import type { ReportEvent, ReportPayload } from '../report/payload';
import type { TunePayload } from '../report/tune/types';
import type {
  BootMetric,
  AutotuneRequest,
  DeviationResponse,
  HistoryFileText,
  MetricHistoryResponse,
  EventDetail,
  EventsListResponse,
  CleanPreviewResponse,
  CleanRequest,
  JobDetail,
  AlertGroupsResponse,
  JobIdResponse,
  RelatedResponse,
  RelationsResponse,
  JobKind,
  JobSnapshot,
  JobStatus,
  JobsListResponse,
  MetricCreateRequest,
  MetricMutationResponse,
  MetricParseResponse,
  MetricSourceResponse,
  MetricsListResponse,
  MetricUpdateRequest,
  OkResponse,
  OsiImportRequest,
  OsiImportResponse,
  OsiInspectResponse,
  OverviewMetric,
  OverviewSnapshot,
  RunRequest,
  TuneRequest,
  TuneResponse,
  UnlockRequest,
} from './payload';

/** The one-shot session token, read once from the boot URL's query string. */
export const TOKEN: string = new URLSearchParams(location.search).get('token') || '';

function buildUrl(path: string, params?: Record<string, string>): string {
  const u = new URL(path, location.origin);
  u.searchParams.set('token', TOKEN);
  if (params) for (const [k, v] of Object.entries(params)) u.searchParams.set(k, v);
  return u.toString();
}

// ---- platform mode (`dtk serve`'s /api/v1) ----------------------------------
//
// Under `dtk serve` the page reads `/api/v1/projects/<p>/…` instead of the
// local routes. That API speaks the MCP read contract — ISO-8601 timestamps,
// errors as `{"error": …}` — and refuses unknown query parameters, so no
// `?token=` rides along: the bearer is the front proxy's business.

let platformApiBase: string | null = null;

/** Switch every read below to `dtk serve`'s `/api/v1` rooted at *apiBase*. */
export function usePlatformApi(apiBase: string): void {
  platformApiBase = apiBase.replace(/\/+$/, '');
}

function platformUrl(path: string, params?: Record<string, string>): string {
  const u = new URL(`${platformApiBase}${path}`, location.origin);
  if (params) for (const [k, v] of Object.entries(params)) u.searchParams.set(k, v);
  return u.toString();
}

/** ISO-8601 (the `/api/v1` contract) → ms-epoch (the cockpit's); `null` stays `null`. */
function isoToMs(value: unknown): number | null {
  if (typeof value !== 'string') return typeof value === 'number' ? value : null;
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? null : ms;
}

/** Adapt a `/api/v1` status row (`get_metric_status`) to the cockpit's ms-epoch row. */
export function fromPublicRow(row: OverviewMetric): OverviewMetric {
  const r = row as unknown as Record<string, unknown>;
  const alerts = { ...(row.alerts ?? {}) } as unknown as Record<string, unknown>;
  alerts.last_ts = isoToMs(alerts.last_ts);
  const spark = (r.spark as Array<[unknown, number | null]> | undefined) ?? [];
  const anoms = (r.spark_anoms as unknown[] | undefined) ?? [];
  return {
    ...row,
    last_point: isoToMs(r.last_point),
    first_point_in_window: isoToMs(r.first_point_in_window),
    alerts: alerts as unknown as OverviewMetric['alerts'],
    spark: spark
      .map(([t, v]): [number | null, number | null] => [isoToMs(t), v])
      .filter((p): p is [number, number | null] => p[0] !== null),
    spark_anoms: anoms.map(isoToMs).filter((t): t is number => t !== null),
  };
}

/** Build a fully-qualified metric detail URL (used for the overlay iframe + "Open dashboard"-style links). */
export function metricUrl(name: string, windowPreset: string): string {
  if (platformApiBase !== null) {
    return platformUrl(`/metrics/${encodeURIComponent(name)}/report`, { window: windowPreset });
  }
  return buildUrl(`/metric/${encodeURIComponent(name)}`, { window: windowPreset });
}

async function readError(res: Response): Promise<Error> {
  const text = await res.text().catch(() => '');
  // `/api/v1` answers `{"error": "…"}`; the local server answers plain text.
  try {
    const parsed = JSON.parse(text) as { error?: unknown };
    if (parsed && typeof parsed.error === 'string') return new Error(parsed.error);
  } catch {
    // not JSON — use the text as is
  }
  return new Error(text || `HTTP ${res.status}`);
}

async function apiGet<T>(path: string, params?: Record<string, string>): Promise<T> {
  const res = await fetch(buildUrl(path, params));
  if (!res.ok) throw await readError(res);
  return res.json() as Promise<T>;
}

async function apiPost<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(buildUrl(path), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw await readError(res);
  return res.json() as Promise<T>;
}

// `/api/overview` (the monolithic all-metrics endpoint) is deliberately
// unused by the cockpit: on a production-sized project it serializes a full
// stats read for every metric on one DB connection, which can take minutes —
// long enough for the browser to abort the request while the page shows an
// endless spinner. `fetchMetricStats` below hits the per-metric endpoint
// instead, so the page can load incrementally (see ui.ts's `loadOverview`).

/** One metric's overview row — the incremental unit the cockpit fetches. */
export async function fetchMetricStats(name: string, windowPreset: string): Promise<OverviewMetric> {
  if (platformApiBase !== null) {
    const res = await fetch(
      platformUrl(`/metrics/${encodeURIComponent(name)}/status`, { window: windowPreset }),
    );
    if (!res.ok) throw await readError(res);
    return fromPublicRow((await res.json()) as OverviewMetric);
  }
  return apiGet<OverviewMetric>(`/api/stats/${encodeURIComponent(name)}`, { window: windowPreset });
}

/**
 * The server-cached overview (`dtk serve --overview-refresh`, RFC 0001 4b·2): every
 * known row in one request, or only those changed after *since* (the last `cursor`).
 * Rows come back in the cockpit's ms-epoch shape.
 */
export async function fetchOverview(windowPreset: string, since?: number): Promise<OverviewSnapshot> {
  const params: Record<string, string> = { window: windowPreset };
  if (since !== undefined) params.since = String(since);
  const res = await fetch(platformUrl('/overview', params));
  if (!res.ok) throw await readError(res);
  const snap = (await res.json()) as OverviewSnapshot;
  return { ...snap, rows: snap.rows.map(fromPublicRow) };
}

// ---- platform writes (`dtk serve --enable-writes`, RFC 0001 4c·2) ------------
//
// The same callbacks as the local cockpit, over `/api/v1`'s POST routes. A POST
// there is JSON, same-origin, and acts as the person the proxy names; the two-step
// actions (unlock, clean) take the token their preview returned.

/** A `/api/v1` job row (`get_job` / `list_jobs`), ISO timestamps. */
interface PlatformJob {
  job_id: string;
  kind: string;
  label: string;
  status: string;
  exit_code: number | null;
  started_at: string | null;
  finished_at: string | null;
  log_tail?: string[];
}

const JOB_LOG_TAIL = 200;

async function platformPost<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(platformUrl(path), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw await readError(res);
  return res.json() as Promise<T>;
}

async function platformGet<T>(path: string, params?: Record<string, string>): Promise<T> {
  const res = await fetch(platformUrl(path, params));
  if (!res.ok) throw await readError(res);
  return res.json() as Promise<T>;
}

function fromPlatformJob(j: PlatformJob): JobSnapshot {
  const kinds: JobKind[] = ['run', 'autotune', 'unlock', 'clean', 'tune'];
  return {
    id: j.job_id,
    kind: (kinds as string[]).includes(j.kind) ? (j.kind as JobKind) : 'run',
    label: j.label,
    status: j.status as JobStatus,
    returncode: j.exit_code,
    url: null,
    started_at: isoToMs(j.started_at) ?? Date.now(),
    finished_at: isoToMs(j.finished_at),
  };
}

/** Confirmation tokens from the last clean preview, per metric (two-step clean). */
const cleanTokens = new Map<string, string>();

export async function fetchJobs(): Promise<JobsListResponse> {
  if (platformApiBase !== null) {
    const data = await platformGet<{ jobs: PlatformJob[] }>('/jobs', { limit: '20' });
    return { jobs: data.jobs.map(fromPlatformJob) };
  }
  return apiGet<JobsListResponse>('/api/jobs');
}

export async function fetchJobDetail(id: string, offset: number): Promise<JobDetail> {
  if (platformApiBase !== null) {
    // The platform keeps a job's last lines, not an offset-addressable log: page
    // through that tail by position.
    const j = await platformGet<PlatformJob>(`/jobs/${encodeURIComponent(id)}`, {
      tail: String(JOB_LOG_TAIL),
    });
    const lines = j.log_tail ?? [];
    const snap = fromPlatformJob(j);
    return {
      id: snap.id,
      kind: snap.kind,
      label: snap.label,
      status: snap.status,
      returncode: snap.returncode,
      url: null,
      lines: lines.slice(Math.min(offset, lines.length)),
      next_offset: Math.max(offset, lines.length),
    };
  }
  return apiGet<JobDetail>(`/api/job/${encodeURIComponent(id)}`, { offset: String(offset) });
}

export async function postRun(req: RunRequest): Promise<JobIdResponse> {
  if (platformApiBase !== null) {
    if (req.force || req.full_refresh) {
      throw new Error('force and full refresh are not available on the platform');
    }
    return platformPost<JobIdResponse>('/jobs/run', {
      select: req.select,
      steps: req.steps,
      from: req.from,
      to: req.to,
    });
  }
  return apiPost<JobIdResponse>('/api/run', req);
}

export function postAutotune(req: AutotuneRequest): Promise<JobIdResponse> {
  return apiPost<JobIdResponse>('/api/autotune', req);
}

export async function postUnlock(req: UnlockRequest): Promise<JobIdResponse> {
  if (platformApiBase !== null) {
    // The page already asked the person to confirm; the token binds it to them.
    const preview = await platformPost<{ confirmation: string }>('/unlock/preview', {
      select: req.select,
    });
    return platformPost<JobIdResponse>('/unlock', {
      select: req.select,
      confirmation: preview.confirmation,
    });
  }
  return apiPost<JobIdResponse>('/api/unlock', req);
}

export function postTune(req: TuneRequest): Promise<TuneResponse> {
  return apiPost<TuneResponse>('/api/tune', req);
}

/** What `dtk clean --select <name>` would delete — the read-only dry-run behind the confirm step. */
export async function fetchCleanPreview(name: string): Promise<CleanPreviewResponse> {
  if (platformApiBase !== null) {
    const preview = await platformPost<CleanPreviewResponse & { confirmation: string }>(
      `/metrics/${encodeURIComponent(name)}/clean/preview`,
      {},
    );
    cleanTokens.set(name, preview.confirmation);
    return preview;
  }
  return apiGet<CleanPreviewResponse>(`/api/clean-preview/${encodeURIComponent(name)}`);
}

/** Spawn the real `dtk clean --select <metric> --execute` as a pipeline job. */
export async function postClean(req: CleanRequest): Promise<JobIdResponse> {
  if (platformApiBase !== null) {
    const confirmation = cleanTokens.get(req.metric);
    if (!confirmation) throw new Error('preview the clean first');
    cleanTokens.delete(req.metric);
    return platformPost<JobIdResponse>(`/metrics/${encodeURIComponent(req.metric)}/clean`, {
      confirmation,
    });
  }
  return apiPost<JobIdResponse>('/api/clean', req);
}

export async function postStopJob(id: string): Promise<OkResponse> {
  if (platformApiBase !== null) {
    await platformPost<unknown>(`/jobs/${encodeURIComponent(id)}/stop`, {});
    return { ok: true };
  }
  return apiPost<OkResponse>(`/api/job/${encodeURIComponent(id)}/stop`, {});
}

// ---- metric CRUD (see detectkit/control/actions.py + queries.metric_entries) ----

/** The refreshed session metric list (used to re-sync after a create/update/delete elsewhere). */
export function fetchMetricsList(): Promise<MetricsListResponse> {
  return apiGet<MetricsListResponse>('/api/metrics');
}

// On the platform (RFC 0001 4c·2b) every config change goes through the config store:
// a pull request in `pr` mode (nothing is live until it is merged), the file in place in
// `local` mode. The adapters below keep the editor's contract.

interface PlatformSubmit {
  mode: string;
  pull_request?: string | null;
  summary?: string;
  name?: string;
  file?: string;
  renamed_from?: string | null;
  note?: string | null;
}

/** The metric list as the boot payload shapes it, re-read after a change. */
async function platformMetricsList(): Promise<BootMetric[]> {
  const res = await platformGet<{ metrics: BootMetric[] }>('/metrics');
  return res.metrics.map((m) => ({
    name: m.name,
    dir: m.dir,
    file: m.file,
    tags: m.tags,
    interval_seconds: m.interval_seconds,
    enabled: m.enabled,
  }));
}

async function fromPlatformSubmit(name: string, res: PlatformSubmit): Promise<MetricMutationResponse> {
  const pr = res.pull_request ?? null;
  return {
    name: res.name ?? name,
    file: res.file,
    renamed_from: res.renamed_from ?? null,
    note: pr ? null : (res.note ?? null),
    pull_request: pr,
    metrics: await platformMetricsList(),
  };
}

/** One metric's raw YAML text, for the editor overlay. */
export async function fetchMetricSource(name: string): Promise<MetricSourceResponse> {
  if (platformApiBase !== null) {
    const src = await platformGet<{ metric: string; path: string; text: string; digest: string }>(
      `/metrics/${encodeURIComponent(name)}/config-source`,
    );
    let data: Record<string, unknown> | null = null;
    let parseError: string | null = null;
    try {
      data = (await postMetricParse(src.text)).data;
    } catch (e) {
      parseError = (e as Error).message;
    }
    const slash = src.path.lastIndexOf('/');
    return {
      name: src.metric,
      dir: slash > 0 ? src.path.slice(0, slash) : '',
      file: src.path,
      text: src.text,
      digest: src.digest,
      data,
      parse_error: parseError,
    };
  }
  return apiGet<MetricSourceResponse>(`/api/metric-source/${encodeURIComponent(name)}`);
}

export async function postMetricCreate(req: MetricCreateRequest): Promise<MetricMutationResponse> {
  if (platformApiBase !== null) {
    const res = await platformPost<PlatformSubmit>('/proposals', {
      yaml: req.text,
      folder: req.folder ?? '',
    });
    return fromPlatformSubmit('', res);
  }
  return apiPost<MetricMutationResponse>('/api/metric-create', req);
}

export async function postMetricUpdate(
  name: string,
  req: MetricUpdateRequest,
): Promise<MetricMutationResponse> {
  if (platformApiBase !== null) {
    const res = await platformPost<PlatformSubmit>(`/metrics/${encodeURIComponent(name)}/proposals`, {
      yaml: req.text,
      base_digest: req.digest ?? '',
    });
    return fromPlatformSubmit(name, res);
  }
  return apiPost<MetricMutationResponse>(`/api/metric/${encodeURIComponent(name)}/update`, req);
}

/** Builds the required `{confirm: name}` body itself — the server refuses a delete without it. */
export async function postMetricDelete(name: string): Promise<MetricMutationResponse> {
  if (platformApiBase !== null) {
    // The editor already asked the person to confirm; the token binds it to them.
    const m = encodeURIComponent(name);
    const preview = await platformPost<{ confirmation: string }>(`/metrics/${m}/delete/preview`, {});
    const res = await platformPost<PlatformSubmit>(`/metrics/${m}/delete`, {
      confirmation: preview.confirmation,
    });
    return fromPlatformSubmit(name, res);
  }
  return apiPost<MetricMutationResponse>(`/api/metric/${encodeURIComponent(name)}/delete`, {
    confirm: name,
  });
}

// ---- metric-builder helpers: raw-text validation + OSI import (see detectkit/control/drafts.py / detectkit/semantic/) ----

/** Validate raw metric YAML text and get back its parsed mapping (the Builder tab's seed). */
export function postMetricParse(text: string): Promise<MetricParseResponse> {
  if (platformApiBase !== null) return platformPost<MetricParseResponse>('/drafts/parse', { text });
  return apiPost<MetricParseResponse>('/api/metric-parse', { text });
}

/** Inspect a pasted OSI semantic model document: models -> their metric/dataset names. */
export function postOsiInspect(text: string): Promise<OsiInspectResponse> {
  if (platformApiBase !== null) return platformPost<OsiInspectResponse>('/drafts/osi-inspect', { text });
  return apiPost<OsiInspectResponse>('/api/osi-inspect', { text });
}

/** Compile one OSI model metric into a native metric scaffold (query + seeded fields). */
export function postOsiImport(req: OsiImportRequest): Promise<OsiImportResponse> {
  if (platformApiBase !== null) return platformPost<OsiImportResponse>('/drafts/osi-import', req);
  return apiPost<OsiImportResponse>('/api/osi-import', req);
}

// ---- anomaly events across metrics (RFC 0002) — the same ISO contract on both doors ----

export interface EventsQuery {
  multiMetric: boolean;
  includeUnalerted: boolean;
}

/** The window's anomaly events, newest first. */
export async function fetchEvents(windowPreset: string, q: EventsQuery): Promise<EventsListResponse> {
  const params: Record<string, string> = {
    window: windowPreset,
    multi_metric: String(q.multiMetric),
    include_unalerted: String(q.includeUnalerted),
  };
  if (platformApiBase !== null) {
    const res = await fetch(platformUrl('/events', { ...params, limit: '200' }));
    if (!res.ok) throw await readError(res);
    return (await res.json()) as EventsListResponse;
  }
  return apiGet<EventsListResponse>('/api/events', { ...params, limit: '200' });
}

/** How every metric of the project relates (the Families view); `derived` runs the 30-day lint. */
export async function fetchRelations(derived: boolean): Promise<RelationsResponse> {
  const params = { derived: String(derived) };
  if (platformApiBase !== null) return platformGet<RelationsResponse>('/relations', params);
  return apiGet<RelationsResponse>('/api/relations', params);
}

/** One metric's relations (`get_related_metrics`), for the detail overlay. */
export async function fetchRelated(metric: string): Promise<RelatedResponse> {
  if (platformApiBase !== null) {
    return platformGet<RelatedResponse>(`/metrics/${encodeURIComponent(metric)}/related`);
  }
  return apiGet<RelatedResponse>(`/api/related/${encodeURIComponent(metric)}`);
}

/** Alert groups active in the window (`list_alert_groups`), newest opened first. */
export async function fetchAlertGroups(windowPreset: string, openOnly: boolean): Promise<AlertGroupsResponse> {
  const params: Record<string, string> = { window: windowPreset };
  if (openOnly) params.status = 'open';
  if (platformApiBase !== null) {
    return platformGet<AlertGroupsResponse>('/alert-groups', { ...params, limit: '200' });
  }
  return apiGet<AlertGroupsResponse>('/api/alert-groups', params);
}

/** The platform's audit log, newest first (operator and up; `dtk serve --enable-writes`). */
export function fetchAudit(limit = 300): Promise<AuditResponse> {
  return platformGet<AuditResponse>('/audit', { limit: String(limit) });
}

/** One event in full (members, edges, neighbours). Use the listing's window. */
export async function fetchEvent(id: string, windowPreset: string): Promise<EventDetail> {
  if (platformApiBase !== null) {
    const res = await fetch(platformUrl(`/events/${encodeURIComponent(id)}`, { window: windowPreset }));
    if (!res.ok) throw await readError(res);
    return (await res.json()) as EventDetail;
  }
  return apiGet<EventDetail>(`/api/event/${encodeURIComponent(id)}`, { window: windowPreset });
}

// ---- the metric page and the incident page (RFC 0004) -----------------------

/** The report's data for the metric page's chart (wider than the range: the view is the range). */
export async function fetchReportPayload(name: string, windowPreset: string): Promise<ReportPayload> {
  const m = encodeURIComponent(name);
  // without the events line: it scans the whole project, so the page asks for it after the chart
  if (platformApiBase !== null) {
    return platformGet<ReportPayload>(`/metrics/${m}/report-payload`, { window: windowPreset, events: 'false' });
  }
  return apiGet<ReportPayload>(`/api/report/${m}`, { window: windowPreset, events: '0' });
}

/**
 * When the pipeline last touched each metric (`_dtk_tasks`, ISO): one cheap read that
 * tells the page whether a refresh would show anything new.
 */
export async function fetchActivity(): Promise<Record<string, string>> {
  const res =
    platformApiBase !== null
      ? await platformGet<{ activity: Record<string, string> }>('/activity')
      : await apiGet<{ activity: Record<string, string> }>('/api/activity');
  return res.activity ?? {};
}

/** The report's "part of anomaly events" line, read after the chart is drawn. */
export async function fetchReportEvents(name: string, windowPreset: string): Promise<ReportEvent[]> {
  const m = encodeURIComponent(name);
  const res =
    platformApiBase !== null
      ? await platformGet<{ events: ReportEvent[] }>(`/metrics/${m}/report-events`, { window: windowPreset })
      : await apiGet<{ events: ReportEvent[] }>(`/api/report-events/${m}`, { window: windowPreset });
  return res.events ?? [];
}

/** The History tab: archived versions, labels files, autotune runs, the last run. */
export async function fetchHistory(name: string): Promise<MetricHistoryResponse> {
  const m = encodeURIComponent(name);
  if (platformApiBase !== null) return platformGet<MetricHistoryResponse>(`/metrics/${m}/history`);
  return apiGet<MetricHistoryResponse>(`/api/history/${m}`);
}

/** One archived file's text. */
export async function fetchHistoryFile(name: string, file: string): Promise<HistoryFileText> {
  const m = encodeURIComponent(name);
  if (platformApiBase !== null) return platformGet<HistoryFileText>(`/metrics/${m}/history-file`, { file });
  return apiGet<HistoryFileText>(`/api/history-file/${m}`, { file });
}

/** The incident page's chart: each member's gap from its expected value over time. */
export async function fetchDeviation(id: string, windowPreset: string): Promise<DeviationResponse> {
  if (platformApiBase !== null) {
    return platformGet<DeviationResponse>(`/events/${encodeURIComponent(id)}/deviation`, { window: windowPreset });
  }
  return apiGet<DeviationResponse>(`/api/event/${encodeURIComponent(id)}/deviation`, { window: windowPreset });
}

/**
 * The tune cockpit's payload for the Tune tab. Locally the buttons post back to
 * `dtk ui`; on `dtk serve` the payload comes from `/tune/<p>/<m>?payload=1` with the
 * platform's buttons for the viewer's role.
 */
export async function fetchTunePayload(name: string, tuneUrl: string | null): Promise<TunePayload> {
  if (tuneUrl !== null) {
    const res = await fetch(new URL(`${tuneUrl}?payload=1`, location.origin).toString());
    if (!res.ok) throw await readError(res);
    return (await res.json()) as TunePayload;
  }
  return apiGet<TunePayload>(`/api/tune-payload/${encodeURIComponent(name)}`);
}

/** The metric's YAML text, read-only (the Settings tab for a viewer who can't edit). */
export async function fetchMetricText(
  name: string,
): Promise<{ text: string; file: string; data: Record<string, unknown> | null; sql: string | null }> {
  const m = encodeURIComponent(name);
  if (platformApiBase !== null) {
    const src = await platformGet<{
      text: string;
      path?: string;
      file?: string;
      data?: Record<string, unknown> | null;
      query_file_text?: string | null;
    }>(`/metrics/${m}/source`);
    return { text: src.text, file: src.path ?? src.file ?? '', data: src.data ?? null, sql: src.query_file_text ?? null };
  }
  const src = await apiGet<MetricSourceResponse>(`/api/metric-source/${m}`);
  return { text: src.text, file: src.file, data: src.data ?? null, sql: src.query_file_text ?? null };
}

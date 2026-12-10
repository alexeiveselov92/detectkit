// Thin fetch layer for the `dtk ui` cockpit's localhost server — and, when
// `dtk serve` serves the same page (RFC 0001 phase 4b), for its read-only
// `/api/v1` (see `usePlatformApi`).
//
// Every route is token-guarded (GET and POST), so the token read from
// location.search rides on every request as a `?token=` query param. Errors
// come back as plain-text bodies (never in the HTTP status line — the server
// mirrors dtk tune's `_reply_error`), so failures surface the server's exact
// message text via `Error.message` for the caller to toast.

import type {
  AutotuneRequest,
  EventDetail,
  EventsListResponse,
  CleanPreviewResponse,
  CleanRequest,
  JobDetail,
  JobIdResponse,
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

export function fetchJobs(): Promise<JobsListResponse> {
  return apiGet<JobsListResponse>('/api/jobs');
}

export function fetchJobDetail(id: string, offset: number): Promise<JobDetail> {
  return apiGet<JobDetail>(`/api/job/${encodeURIComponent(id)}`, { offset: String(offset) });
}

export function postRun(req: RunRequest): Promise<JobIdResponse> {
  return apiPost<JobIdResponse>('/api/run', req);
}

export function postAutotune(req: AutotuneRequest): Promise<JobIdResponse> {
  return apiPost<JobIdResponse>('/api/autotune', req);
}

export function postUnlock(req: UnlockRequest): Promise<JobIdResponse> {
  return apiPost<JobIdResponse>('/api/unlock', req);
}

export function postTune(req: TuneRequest): Promise<TuneResponse> {
  return apiPost<TuneResponse>('/api/tune', req);
}

/** What `dtk clean --select <name>` would delete — the read-only dry-run behind the confirm step. */
export function fetchCleanPreview(name: string): Promise<CleanPreviewResponse> {
  return apiGet<CleanPreviewResponse>(`/api/clean-preview/${encodeURIComponent(name)}`);
}

/** Spawn the real `dtk clean --select <metric> --execute` as a pipeline job. */
export function postClean(req: CleanRequest): Promise<JobIdResponse> {
  return apiPost<JobIdResponse>('/api/clean', req);
}

export function postStopJob(id: string): Promise<OkResponse> {
  return apiPost<OkResponse>(`/api/job/${encodeURIComponent(id)}/stop`, {});
}

// ---- metric CRUD (see detectkit/control/actions.py + queries.metric_entries) ----

/** The refreshed session metric list (used to re-sync after a create/update/delete elsewhere). */
export function fetchMetricsList(): Promise<MetricsListResponse> {
  return apiGet<MetricsListResponse>('/api/metrics');
}

/** One metric's raw YAML text, for the editor overlay. */
export function fetchMetricSource(name: string): Promise<MetricSourceResponse> {
  return apiGet<MetricSourceResponse>(`/api/metric-source/${encodeURIComponent(name)}`);
}

export function postMetricCreate(req: MetricCreateRequest): Promise<MetricMutationResponse> {
  return apiPost<MetricMutationResponse>('/api/metric-create', req);
}

export function postMetricUpdate(name: string, req: MetricUpdateRequest): Promise<MetricMutationResponse> {
  return apiPost<MetricMutationResponse>(`/api/metric/${encodeURIComponent(name)}/update`, req);
}

/** Builds the required `{confirm: name}` body itself — the server refuses a delete without it. */
export function postMetricDelete(name: string): Promise<MetricMutationResponse> {
  return apiPost<MetricMutationResponse>(`/api/metric/${encodeURIComponent(name)}/delete`, {
    confirm: name,
  });
}

// ---- metric-builder helpers: raw-text validation + OSI import (see detectkit/control/drafts.py / detectkit/semantic/) ----

/** Validate raw metric YAML text and get back its parsed mapping (the Builder tab's seed). */
export function postMetricParse(text: string): Promise<MetricParseResponse> {
  return apiPost<MetricParseResponse>('/api/metric-parse', { text });
}

/** Inspect a pasted OSI semantic model document: models -> their metric/dataset names. */
export function postOsiInspect(text: string): Promise<OsiInspectResponse> {
  return apiPost<OsiInspectResponse>('/api/osi-inspect', { text });
}

/** Compile one OSI model metric into a native metric scaffold (query + seeded fields). */
export function postOsiImport(req: OsiImportRequest): Promise<OsiImportResponse> {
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

/** One event in full (members, edges, neighbours). Use the listing's window. */
export async function fetchEvent(id: string, windowPreset: string): Promise<EventDetail> {
  if (platformApiBase !== null) {
    const res = await fetch(platformUrl(`/events/${encodeURIComponent(id)}`, { window: windowPreset }));
    if (!res.ok) throw await readError(res);
    return (await res.json()) as EventDetail;
  }
  return apiGet<EventDetail>(`/api/event/${encodeURIComponent(id)}`, { window: windowPreset });
}

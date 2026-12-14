// `dtk ui` project-level monitoring cockpit renderer.
//
// Self-contained like report.ts: no ESM exports from the bundle, assigns
// `window.__DTK_UI__ = { render }`. Boot payload is the static metric list
// baked by detectkit/ui/html.py; everything else (overview stats, jobs) is
// fetched live from the localhost server (detectkit/ui/server.py) — see
// payload.ts for the wire contracts.
//
// `dtk serve` serves the same page (RFC 0001 phase 4b): the boot payload then
// carries `platform`, every read goes to `/api/v1`, a header switcher moves
// between projects, and the page is read-only — the pipeline panel, jobs,
// editor, tune and clean stay out until writes reach the web (phase 4c).
//
// Structure mirrors report.ts's "small render functions rebuild the DOM from
// state" style rather than a diffing framework: state lives in one `State`
// object here, and each section (tiles/tags/table/drawers) is a pure-ish
// builder in its own module that this file wires up and re-invokes on change.

import { themeToggle } from '../core/theme';
import { esc } from './format';
import {
  fetchCleanPreview,
  fetchJobDetail,
  fetchJobs,
  fetchMetricSource,
  fetchActivity,
  fetchMetricStats,
  fetchOverview,
  postAutotune,
  postClean,
  postRun,
  postStopJob,
  postUnlock,
  fetchDeviation,
  usePlatformApi,
  fetchEvent,
  fetchAlertGroups,
  fetchAudit,
  fetchEvents,
  fetchRelations,
  fetchMetricsList,
} from './api';
import { buildActivityView } from './activity';
import type { AuditViewState } from './audit';
import { buildIncidentsView, newIncidentsState } from './incidents';
import { PLACES, buildPlaceHeading, placeFromQuery, placeHeading, type Place } from './places';
import {
  buildRangeControl,
  fromQuery,
  fromWindowText,
  isLive,
  toQuery,
  windowText,
  type RangeContext,
  type TimeRange,
} from './range';
import { RELATIONS_TABS, buildRelationsView, newRelationsState, type RelationsTab } from './relations';
import { ROOT_CLASS, injectStyle } from './style';
import { injectPageStyle } from './page-style';
import { toast } from './toast';
import { buildTiles } from './tiles';
import { UNTAGGED, buildTags } from './tags';
import { DEFAULT_SORT_DIR, buildMetricsTable, buildPendingRow } from './table';
import type { SortKey, SortState } from './table';
import { buildIncidentPage } from './incident-page';
import { buildMetricPage, metricTabFrom, type MetricPageHandle, type MetricTab } from './metric-page';
import { buildRunPanel } from './run-panel';
import type { RunPanelHandle, RunRequestDraft } from './run-panel';
import { buildJobsDrawer } from './jobs-drawer';
import type { JobsDrawerHandle } from './jobs-drawer';
import { NEW_METRIC_TEMPLATE, openMetricEditor } from './metric-editor';
import type { EditorMode, MetricEditorHandle } from './metric-editor';
import { renderNextSteps } from './next-steps';
import type { NextStepsState } from './next-steps';
import type {
  BootMetric,
  BootPayload,
  CleanPreviewResponse,
  DtkUiGlobal,
  FormMeta,
  JobKind,
  JobSnapshot,
  MetricMutationResponse,
  OverviewMetric,
} from './payload';

/** Per-metric stats fetches in flight at once (the server serializes DB access anyway). */
const STATS_CONCURRENCY = 3;


interface State {
  /** the shared time range (`range.ts`) and its server window text, kept in step */
  range: TimeRange;
  windowPreset: string;
  /**
   * One row per boot metric, always fully populated (never `null`/empty while
   * loading) — a row not yet fetched carries `pending: true` (see
   * `table.ts`'s `buildPendingRow`). The cockpit fetches stats incrementally,
   * one metric at a time, instead of one monolithic `/api/overview` call (see
   * `loadOverview` below).
   */
  metrics: OverviewMetric[];
  jobs: JobSnapshot[];
  followedJobId: string | null;
  followOffset: number;
  tagFilter: string | null;
  sort: SortState;
  /** Post-create guided flow (load data → tune), one metric at a time. */
  nextSteps: NextStepsState | null;
}

/** The phone dock's icons (RFC 0004), one per place; hidden on wide screens. */
const PLACE_ICON: Record<Place, string> = {
  overview: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  incidents: '<path d="M12 3 2.5 20h19L12 3Z"/><path d="M12 10v4.5"/><circle cx="12" cy="17.2" r=".6"/>',
  relations: '<circle cx="6" cy="6" r="2.6"/><circle cx="18" cy="6" r="2.6"/><circle cx="12" cy="18" r="2.6"/><path d="M8 7.5l2.8 8M16 7.5l-2.8 8M8.6 6h6.8"/>',
  activity: '<path d="M3 12h4l2.5-6 5 12 2.5-6h4"/>',
};

function render(boot: BootPayload, mount: HTMLElement): void {
  injectStyle();
  injectPageStyle();
  mount.classList.add(ROOT_CLASS);
  mount.innerHTML = '';

  const root = document.createElement('div');
  root.className = `${ROOT_CLASS}-root`;
  mount.appendChild(root);

  // The session's known metrics, refreshed in place after every create/update/
  // delete (see `applyMetricsList` below) — everything that used to read the
  // static `boot.metrics` now reads this instead.
  let metricsList: BootMetric[] = boot.metrics;

  // Alert-channel/profile names for the metric Builder's pickers (older
  // payloads may omit it — the editor degrades to free-text inputs).
  const formMeta: FormMeta = boot.form_meta ?? { channels: [], profiles: [], default_profile: null };

  // Served by `dtk serve`: read `/api/v1`, and offer no write action.
  const platform = boot.platform ?? null;
  const writable = platform === null;
  // On the platform with --enable-writes, the viewer's role turns actions on
  // (RFC 0001 4c·2); the server checks the role again on every one.
  const ROLE_RANK: Record<string, number> = { reader: 0, editor: 1, operator: 2, admin: 3 };
  const rank = writable ? 3 : (ROLE_RANK[platform?.writes?.role ?? ''] ?? -1);
  const canRun = rank >= 1;
  const canUnlock = rank >= 2;
  const canClean = rank >= 3;
  // Config changes (4c·2b): with --config-writes an editor saves through the store, a
  // pull request in `pr` mode. Delete stays admin-only, the audit view operator and up.
  const configMode = writable ? null : (platform?.writes?.config_writes ?? null);
  const canEdit = writable || (rank >= 1 && configMode !== null);
  const canDelete = writable || (rank >= 3 && configMode !== null);
  const canAudit = !writable && rank >= 2;
  // The tune cockpit on the platform (RFC 0001 4d): a page of its own, for every viewer.
  // Apply and Save incidents appear in it only for the roles that may use them.
  const tuneBase = platform?.tune_base ?? null;
  const platformTuneUrl = (name: string): string | null =>
    tuneBase ? `${tuneBase}${encodeURIComponent(boot.project)}/${encodeURIComponent(name)}` : null;
  if (platform) usePlatformApi(platform.api_base);

  // The range: the address (`?from=&to=`, or an older `?window=`), else the boot's.
  const initialRange: TimeRange =
    fromQuery(new URLSearchParams(location.search)) ??
    fromWindowText(boot.initial_window || '30d') ?? { kind: 'last', seconds: 30 * 86400 };
  const state: State = {
    range: initialRange,
    windowPreset: windowText(initialRange),
    metrics: metricsList.map(buildPendingRow),
    jobs: [],
    followedJobId: null,
    followOffset: 0,
    tagFilter: null,
    sort: { key: 'alerts', dir: DEFAULT_SORT_DIR.alerts },
    nextSteps: null,
  };

  // The page shown under the header: a place, a metric page or an incident page
  // (RFC 0004). `?metric=<name>&tab=` and `?incident=<id>` hold it, so Back, a reload
  // and an alert's link all reopen it.
  type Page =
    | { kind: 'place' }
    | { kind: 'metric'; handle: MetricPageHandle }
    | { kind: 'incident'; id: string; el: HTMLElement };
  let page: Page = { kind: 'place' };
  let editorHandle: MetricEditorHandle | null = null;
  let jobsPollHandle: number | undefined;
  let jobDetailHandle: number | undefined;

  // ---- select-field options (metric names + tag:x), from the known list -----
  // (name/tags are known up front — no need to wait on any per-metric fetch)
  function selectOptions(): string[] {
    const names = new Set<string>();
    const tags = new Set<string>();
    for (const m of metricsList) {
      names.add(m.name);
      for (const t of m.tags) tags.add(t);
    }
    return [...names, ...[...tags].map((t) => `tag:${t}`)];
  }

  function pipelineBusy(): { busy: boolean; reason: string } {
    const running = state.jobs.find((j) => j.status === 'running' && j.kind !== 'tune');
    if (running) return { busy: true, reason: `a pipeline job is already running (${running.label})` };
    return { busy: false, reason: '' };
  }

  // ---- header ---------------------------------------------------------------
  const header = document.createElement('div');
  header.className = 'dtk-ui-header';
  root.appendChild(header);

  // The toolbar is pinned to the top via CSS `position:sticky`; toggle a
  // `.stuck` class so its divider + shadow appear only once it's actually
  // pinned (not at rest at the very top). The document is the scroll container.
  const onScroll = (): void => {
    header.classList.toggle('stuck', window.scrollY > 4);
  };
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();

  const brand = document.createElement('div');
  brand.className = 'dtk-ui-brand';
  // The mark and the name go home (the Overview, keeping the range), like any site's logo.
  const home = document.createElement('a');
  home.className = 'dtk-ui-brand-home';
  home.title = 'Overview';
  home.innerHTML =
    `<span class="dtk-ui-brand-dot"></span>` +
    `<span class="dtk-ui-brand-name">detectkit · <b>${esc(boot.project)}</b></span>`;
  const homeHref = (): string => {
    const url = new URL(location.href);
    for (const key of ['view', 'metric', 'tab', 'incident', 'blips']) url.searchParams.delete(key);
    return url.toString();
  };
  home.href = homeHref();
  const refreshHome = (): void => {
    home.href = homeHref();
  };
  home.addEventListener('mouseenter', refreshHome);
  home.addEventListener('focus', refreshHome);
  home.addEventListener('click', (e) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    goTo('overview');
  });
  brand.appendChild(home);
  header.appendChild(brand);

  if (platform && platform.projects.length > 1) {
    // One page per project: switching navigates, keeping the window preset.
    const sel = document.createElement('select');
    sel.className = 'dtk-ui-projectsel';
    sel.title = 'Switch project';
    for (const name of platform.projects) {
      const opt = document.createElement('option');
      opt.value = name;
      opt.textContent = name;
      opt.selected = name === boot.project;
      sel.appendChild(opt);
    }
    sel.onchange = (): void => {
      const target = new URL(platform.ui_base + encodeURIComponent(sel.value), location.origin);
      const q = toQuery(state.range);
      target.searchParams.set('from', q.from);
      if (q.to) target.searchParams.set('to', q.to);
      location.href = target.toString();
    };
    // the switcher stays outside the home link: choosing a project must not also go home
    const nameEl = home.querySelector('.dtk-ui-brand-name');
    if (nameEl) nameEl.textContent = 'detectkit';
    const sep = document.createElement('span');
    sep.className = 'dtk-ui-brand-name';
    sep.textContent = '·';
    home.after(sep, sel);
  }
  if (platform) {
    const ro = document.createElement('span');
    ro.className = 'dtk-ui-readonly';
    const role = platform.writes?.role ?? null;
    if (canRun && role) {
      ro.textContent = role;
      ro.title = `Served by dtk serve: you act as ${role}. Every action is checked and audited.`;
    } else {
      ro.textContent = 'read-only';
      ro.title = platform.writes
        ? 'Served by dtk serve: your role here is read-only.'
        : 'Served by dtk serve: viewing only. Runs and config changes go through MCP.';
    }
    brand.appendChild(ro);
  }

  const headerRight = document.createElement('div');
  headerRight.className = 'dtk-ui-header-right';
  header.appendChild(headerRight);

  // ---- the four places (RFC 0004): Overview · Incidents · Relations · Activity ----
  // The place is held in `?view=` (old names — events, groups, families, audit,
  // metrics — map to the new places), the Relations tab in `?tab=` and the
  // Incidents blip toggle in `?blips=1`, so a reload or a shared link reopens it.
  const showActivity = canRun || canAudit;
  const places: readonly Place[] = PLACES.filter((p) => p !== 'activity' || showActivity);
  const query = new URLSearchParams(location.search);
  let view: Place = placeFromQuery(query.get('view'), places);
  const incState = newIncidentsState();
  incState.showBlips = query.get('blips') === '1';
  const askedTab = query.get('tab') as RelationsTab | null;
  const relState = newRelationsState(askedTab && RELATIONS_TABS.includes(askedTab) ? askedTab : 'families');
  const auState: AuditViewState = { data: null, loading: false, error: null, failuresOnly: false };

  function setQuery(key: string, value: string | null): void {
    const here = new URL(location.href);
    if (value === null) here.searchParams.delete(key);
    else here.searchParams.set(key, value);
    history.replaceState(null, '', here.toString());
  }
  function ensureViewData(v: Place): void {
    if (v === 'incidents' && !incState.events && !incState.loading) void loadIncidents();
    if (v === 'relations' && !relState.data && !relState.loading) void loadRelations(false);
    if (v === 'activity') {
      if (canAudit && !auState.data && !auState.loading) void loadAudit();
      if (canRun) {
        void refreshJobs();
        ensureJobsPolling();
      }
    }
  }
  const nav = document.createElement('nav');
  nav.className = 'dtk-ui-nav';
  nav.setAttribute('aria-label', 'Places');
  function goTo(value: Place): void {
    if (view === value && page.kind === 'place') return;
    const fromPage = page.kind !== 'place';
    if (!leavePage()) return;
    // leaving a page adds a history entry, so Back returns to it; the setQuery
    // calls below then edit that new entry in place
    if (fromPage) history.pushState({ dtk: true }, '', location.href);
    view = value;
    nav.querySelectorAll<HTMLElement>('[data-place]').forEach((b) => {
      const on = b.dataset.place === value;
      b.classList.toggle('on', on);
      if (on) b.setAttribute('aria-current', 'page');
      else b.removeAttribute('aria-current');
    });
    setQuery('metric', null);
    setQuery('tab', null);
    setQuery('incident', null);
    setQuery('view', value === 'overview' ? null : value);
    setQuery('tab', value === 'relations' && relState.tab !== 'families' ? relState.tab : null);
    setQuery('blips', value === 'incidents' && incState.showBlips ? '1' : null);
    ensureViewData(value);
    syncRangeControl();
    renderContent();
    window.scrollTo({ top: 0 });
  }
  for (const value of places) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.dataset.place = value;
    btn.className = 'dtk-ui-nav-btn' + (view === value ? ' on' : '');
    if (view === value) btn.setAttribute('aria-current', 'page');
    btn.innerHTML =
      `<svg class="dtk-ui-nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ` +
      `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${PLACE_ICON[value]}</svg>` +
      `<span>${esc(placeHeading(value).label)}</span>`;
    btn.title = placeHeading(value).purpose;
    btn.onclick = (): void => goTo(value);
    nav.appendChild(btn);
  }
  nav.style.setProperty('--dock-n', String(places.length));
  header.insertBefore(nav, headerRight);

  // ---- the place bar: the place's heading, and the shared time range beside it ----
  const placeBar = document.createElement('div');
  placeBar.className = 'dtk-place-bar';
  const placeHead = document.createElement('div');
  placeBar.appendChild(placeHead);
  const rangeCtl = buildRangeControl({
    initial: state.range,
    onChange: (r) => applyRange(r),
    context: () => incidentContext(),
  });
  placeBar.appendChild(rangeCtl.el);

  function applyRange(r: TimeRange): void {
    state.range = r;
    state.windowPreset = windowText(r);
    rangeCtl.set(r);
    if (page.kind === 'metric') page.handle.setRange(r);
    // Keep the range in the address so a reload or a shared link reopens it.
    const q = toQuery(r);
    setQuery('window', null);
    setQuery('from', q.from);
    setQuery('to', q.to);
    incState.events = null;
    incState.groups = null;
    if (view === 'incidents') void loadIncidents();
    void loadOverview();
  }

  /** "Around the open incident": the expanded incident, padded by its own length. */
  function incidentContext(): RangeContext | null {
    if (view !== 'incidents' || !incState.events) return null;
    const id = [...incState.expanded][0];
    const ev = incState.events.events.find((e) => e.id === id);
    if (!ev) return null;
    const a = Date.parse(ev.start);
    const b = Date.parse(ev.end);
    const pad = Math.max(2 * 3600_000, b - a);
    const end = ev.open || b + pad >= Date.now() ? null : b + pad;
    return { label: 'Around the incident you opened', range: { kind: 'abs', start: a - pad, end } };
  }

  // The range applies to Overview, Incidents and the metric page; Relations and
  // Activity don't read it, and an incident page shows the incident it was opened on.
  function syncRangeControl(): void {
    const hide =
      page.kind === 'incident' ||
      (page.kind === 'metric' && !['chart', 'incidents'].includes(page.handle.tab())) ||
      (page.kind === 'place' && (view === 'relations' || view === 'activity'));
    rangeCtl.el.style.display = hide ? 'none' : '';
    if (page.kind === 'metric') placeHead.replaceChildren(page.handle.head);
    else if (page.kind === 'incident') placeHead.replaceChildren();
    else placeHead.replaceChildren(buildPlaceHeading(view));
    placeBar.classList.toggle('dtk-place-bar-page', page.kind !== 'place');
    nav.querySelectorAll<HTMLElement>('[data-place]').forEach((b) => {
      const here = page.kind === 'metric' ? 'overview' : page.kind === 'incident' ? 'incidents' : view;
      b.classList.toggle('on', b.dataset.place === here);
    });
  }

  // A live range checks every minute, while the page is visible, whether the pipeline
  // wrote anything (one cheap read of each metric's last run), and re-reads only the
  // metrics that moved: a 10-minute metric reloads about every 10 minutes, not every
  // minute. When the stamps can't be read it falls back to reloading.
  let activitySeen: Record<string, string> | null = null;
  void fetchActivity()
    .then((a) => {
      activitySeen = a;
    })
    .catch(() => undefined);
  async function movedSinceLastLook(): Promise<Set<string> | null> {
    let current: Record<string, string>;
    try {
      current = await fetchActivity();
    } catch {
      return null;
    }
    const before = activitySeen;
    activitySeen = current;
    if (before === null) return null;
    const moved = new Set<string>();
    for (const [name, stamp] of Object.entries(current)) if (before[name] !== stamp) moved.add(name);
    return moved;
  }
  window.setInterval(() => {
    rangeCtl.refresh();
    if (!isLive(state.range) || document.visibilityState !== 'visible') return;
    if (page.kind === 'incident') return;
    void movedSinceLastLook().then((moved) => {
      if (moved !== null && moved.size === 0) return;
      if (page.kind === 'metric') {
        if (moved === null || moved.has(page.handle.name)) void loadOverview(true, moved);
      } else if (view === 'overview') {
        void loadOverview(true, moved);
      }
      if (page.kind === 'place' && view === 'incidents' && incState.expanded.size === 0) void loadIncidents();
    });
  }, 60_000);

  const refreshBtn = document.createElement('button');
  refreshBtn.type = 'button';
  refreshBtn.className = 'dtk-ui-iconbtn';
  refreshBtn.title = 'Refresh';
  refreshBtn.textContent = '⟳';
  refreshBtn.onclick = (): void => {
    if (view === 'incidents') void loadIncidents();
    if (view === 'relations') void loadRelations(relState.data?.looks_derived != null);
    if (view === 'activity' && canAudit) void loadAudit();
    if (view === 'activity' && canRun) void refreshJobs();
    void loadOverview();
  };
  headerRight.appendChild(refreshBtn);

  const runPipelineBtn = document.createElement('button');
  runPipelineBtn.type = 'button';
  runPipelineBtn.className = 'dtk-ui-runbtn';
  runPipelineBtn.textContent = 'Run pipeline';
  runPipelineBtn.onclick = (): void => openRunPanel();
  if (canRun) headerRight.appendChild(runPipelineBtn);

  const newMetricBtn = document.createElement('button');
  newMetricBtn.type = 'button';
  newMetricBtn.className = 'dtk-ui-newbtn';
  newMetricBtn.textContent = 'New metric';
  newMetricBtn.onclick = (): void => openMetricEditorCreate();
  if (canEdit) headerRight.appendChild(newMetricBtn);

  // Small "n/N" progress chip — visible only while the incremental per-metric
  // stats load is in flight, hidden the instant it completes.
  const progressChip = document.createElement('span');
  progressChip.className = 'dtk-ui-progresschip';
  progressChip.style.display = 'none';
  headerRight.appendChild(progressChip);

  function setLoadProgress(loaded: number, total: number): void {
    if (total === 0 || loaded >= total) {
      progressChip.style.display = 'none';
      return;
    }
    progressChip.textContent = `${loaded}/${total}`;
    progressChip.style.display = '';
  }

  const jobsChip = document.createElement('button');
  jobsChip.type = 'button';
  jobsChip.className = 'dtk-ui-jobschip';
  jobsChip.innerHTML = '<span class="dtk-ui-jobschip-dot"></span><span>idle</span>';
  jobsChip.onclick = (): void => {
    if (jobsDrawer.isOpen()) jobsDrawer.close();
    else openJobsDrawer();
  };
  if (canRun) headerRight.appendChild(jobsChip);
  const themeBtn = themeToggle();
  if (themeBtn) headerRight.appendChild(themeBtn);

  function updateJobsChip(): void {
    const running = state.jobs.find((j) => j.status === 'running');
    jobsChip.classList.toggle('running', !!running);
    const label = running ? `${running.kind} ${running.label}` : 'idle';
    const span = jobsChip.querySelector('span:last-child');
    if (span) span.textContent = label;
    jobsChip.title = running ? `Started ${new Date(running.started_at).toLocaleString()}` : 'No jobs running';
  }

  // ---- next-steps strip (post-create guided flow), between header and content --
  const nextStepsBox = document.createElement('div');
  nextStepsBox.className = 'dtk-ui-nextsteps-box';
  root.appendChild(nextStepsBox);

  function paintNextSteps(): void {
    renderNextSteps(nextStepsBox, state.nextSteps, {
      onLoad: (metric) => void submitNextStepsLoad(metric),
      onTune: (metric) => openMetric(metric, 'tune'),
      onFollow: (jobId) => followJob(jobId),
      onDismiss: (): void => {
        state.nextSteps = null;
        paintNextSteps();
      },
    });
  }

  /** Spawn `run --steps load,detect` for the freshly created metric (never alert). */
  async function submitNextStepsLoad(metric: string): Promise<void> {
    if (pipelineSubmitPending) return;
    pipelineSubmitPending = true;
    try {
      const res = await postRun({
        select: metric,
        steps: ['load', 'detect'],
        from: null,
        to: null,
        full_refresh: false,
        force: false,
      });
      trackSpawnedJob('run', `run --select ${metric}`, res.job_id, null);
      if (state.nextSteps && state.nextSteps.metric === metric) {
        state.nextSteps = { metric, jobId: res.job_id, phase: 'running' };
        paintNextSteps();
      }
    } catch (e) {
      toast(root, 'error', (e as Error).message);
    } finally {
      pipelineSubmitPending = false;
    }
  }

  /** Reflect the tracked load job's outcome into the strip on every jobs tick. */
  function syncNextStepsFromJobs(): void {
    const st = state.nextSteps;
    if (!st || !st.jobId || st.phase !== 'running') return;
    const job = state.jobs.find((j) => j.id === st.jobId);
    if (!job || job.status === 'running') return;
    state.nextSteps = { ...st, phase: job.status === 'done' ? 'done' : 'failed' };
    paintNextSteps();
  }

  // ---- content (tiles / tags / table), rebuilt on every state change --------
  root.appendChild(placeBar);
  syncRangeControl();
  const content = document.createElement('div');
  content.className = 'dtk-ui-content';
  root.appendChild(content);

  function renderContent(): void {
    // A page keeps its element across repaints (rows landing, a job tick): rebuilding
    // it would drop the chart, the tuner or an editor in the middle of an edit.
    if (page.kind === 'metric') {
      if (!content.contains(page.handle.el)) content.replaceChildren(page.handle.el);
      page.handle.setRow();
      return;
    }
    if (page.kind === 'incident') {
      if (!content.contains(page.el)) content.replaceChildren(page.el);
      return;
    }
    content.innerHTML = '';

    if (view === 'activity') {
      content.appendChild(
        buildActivityView(
          {
            jobs: canRun ? state.jobs : null,
            audit: canAudit ? auState : null,
            sessionOnly: writable,
          },
          {
            onFollow: (jobId) => followJob(jobId),
            onStop: canRun ? (jobId) => void stopJob(jobId) : undefined,
            onToggleFailuresOnly: () => {
              auState.failuresOnly = !auState.failuresOnly;
              renderContent();
            },
          },
          Date.now(),
        ),
      );
      return;
    }
    if (view === 'relations') {
      content.appendChild(
        buildRelationsView(relState, {
          onOpenMetric: (name) => openMetric(name),
          onCheckDerived: () => void loadRelations(true),
          onTab: (tab) => {
            relState.tab = tab;
            setQuery('tab', tab === 'families' ? null : tab);
            renderContent();
          },
          onSelectFamily: (measure) => {
            relState.family = measure;
            renderContent();
          },
          statusOf: (name) => state.metrics.find((m) => m.name === name)?.health?.status ?? null,
        }),
      );
      return;
    }
    if (view === 'incidents') {
      content.appendChild(
        buildIncidentsView(
          incState,
          {
            onOpenMetric: (name) => openMetric(name),
            onOpenIncident: (id) => openIncident(id),
            onToggleBlips: () => {
              incState.showBlips = !incState.showBlips;
              setQuery('blips', incState.showBlips ? '1' : null);
              void loadIncidents();
            },
            loadDetail: async (id) => {
              try {
                return await fetchEvent(id, state.windowPreset);
              } catch (e) {
                toast(root, 'error', (e as Error).message);
                return null;
              }
            },
            repaint: () => renderContent(),
          },
          Date.now(),
        ),
      );
      return;
    }

    const total = metricsList.length;
    if (total === 0) {
      const empty = document.createElement('div');
      empty.className = 'dtk-ui-empty';
      empty.textContent = 'No metrics found for this project/selector.';
      content.appendChild(empty);
      return;
    }

    const landed = state.metrics.filter((m) => !m.pending);
    const failed = landed.filter((m) => m.error !== null);
    // Every metric fetched, and every single one failed — the closest thing
    // left to the old monolithic "failed to load overview" case (a per-metric
    // failure alone just red-flags that one row and never blocks the rest).
    if (landed.length === total && failed.length === total) {
      const banner = document.createElement('div');
      banner.className = 'dtk-ui-banner';
      const detail = failed[0]?.error ?? 'unknown error';
      banner.innerHTML = `<span>Failed to load overview: every metric failed (${esc(detail)}).</span>`;
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'dtk-ui-banner-retry';
      retry.textContent = 'Retry';
      retry.onclick = (): void => void loadOverview();
      banner.appendChild(retry);
      content.appendChild(banner);
    }

    // Tiles get every row (the metrics enabled/total count is config-derived
    // and correct immediately; buildTiles skips pending rows for the stat
    // aggregates itself); the tag rollup reflects only landed rows.
    // "Right now" (the phone's first card, RFC 0004): what is alerting, and one way on.
    const alertingNow = landed.filter((m) => m.health?.status === 'alerting').length;
    const now = document.createElement('div');
    now.className = 'dtk-now' + (alertingNow ? ' alerting' : '');
    now.innerHTML =
      `<div class="dtk-now-k">Right now</div>` +
      `<div class="dtk-now-v">${
        landed.length < total
          ? 'Checking every metric…'
          : alertingNow
            ? `${alertingNow} metric${alertingNow === 1 ? '' : 's'} alerting`
            : 'Nothing is alerting'
      }</div>`;
    if (alertingNow) {
      const go = document.createElement('button');
      go.type = 'button';
      go.className = 'dtk-ui-runbtn';
      go.textContent = 'Open the incidents';
      go.onclick = (): void => goTo('incidents');
      now.appendChild(go);
    }
    content.appendChild(now);
    content.appendChild(buildTiles(state.metrics));
    content.appendChild(
      buildTags(landed, state.tagFilter, (tag) => {
        state.tagFilter = tag;
        renderContent();
      }),
    );

    const filtered =
      state.tagFilter === null
        ? state.metrics
        : state.metrics.filter((m) =>
            state.tagFilter === UNTAGGED ? m.tags.length === 0 : m.tags.includes(state.tagFilter as string),
          );

    const writeActions = {
      onTune: (name: string) => openMetric(name, 'tune'),
      ...(canRun ? { onRun: (name: string) => openRunPanel(name) } : {}),
      ...(canEdit ? { onEdit: (name: string) => openMetric(name, 'settings') } : {}),
    };
    const tableResult = buildMetricsTable(filtered, state.sort, Date.now(), {
      onOpen: (name: string) => openMetric(name),
      onOpenTab: (name: string, tab: string) => openMetric(name, metricTabFrom(tab)),
      watchOf: (name: string) => metricsList.find((m) => m.name === name)?.watch,
      ...writeActions,
      onSortChange: (key: SortKey) => {
        state.sort =
          state.sort.key === key
            ? { key, dir: state.sort.dir === 'asc' ? 'desc' : 'asc' }
            : { key, dir: DEFAULT_SORT_DIR[key] };
        renderContent();
      },
    });
    content.appendChild(tableResult.el);
    tableResult.paint();
  }

  // ---- pages: the metric page and the incident page (RFC 0004) ------------------
  /** Leave the current page; false when an editor with unsaved edits asked to stay. */
  function leavePage(): boolean {
    if (page.kind === 'metric' && !page.handle.leave()) return false;
    page = { kind: 'place' };
    return true;
  }

  /** Point the address at a page; `push` adds a history entry so Back returns. */
  function writeAddress(params: Record<string, string | null>, push: boolean): void {
    const here = new URL(location.href);
    for (const [k, v] of Object.entries(params)) {
      if (v === null) here.searchParams.delete(k);
      else here.searchParams.set(k, v);
    }
    if (push) history.pushState({ dtk: true }, '', here.toString());
    else history.replaceState(history.state, '', here.toString());
  }

  function showPage(): void {
    syncRangeControl();
    renderContent();
    window.scrollTo({ top: 0 });
  }

  function openMetric(name: string, tab: MetricTab = 'chart', push = true): void {
    if (!metricsList.some((m) => m.name === name)) {
      toast(root, 'error', `Unknown metric: ${name}`);
      return;
    }
    if (page.kind === 'metric' && page.handle.name === name) {
      page.handle.setTab(tab);
      return;
    }
    if (!closeEditorIfAllowed() || !leavePage()) return;
    writeAddress({ metric: name, tab: tab === 'chart' ? null : tab, incident: null, view: null, blips: null }, push);
    const handle = buildMetricPage({
      name,
      tab,
      boot: () => metricsList.find((m) => m.name === name),
      row: () => state.metrics.find((m) => m.name === name),
      all: () => metricsList,
      range: () => state.range,
      onRange: (r) => applyRange(r),
      onTab: (t) => {
        writeAddress({ tab: t === 'chart' ? null : t }, false);
        // the tab changes before the call returns; the range shows on Chart and Incidents
        window.setTimeout(syncRangeControl, 0);
      },
      onBack: () => goTo('overview'),
      onOpenMetric: (n) => openMetric(n),
      onOpenIncident: (id) => openIncident(id),
      ...(canRun ? { onRun: (n: string) => openRunPanel(n) } : {}),
      platformTuneUrl: platformTuneUrl(name),
      formMeta,
      ...(canEdit ? { mountEditor: (host: HTMLElement, n: string) => mountInlineEditor(host, n) } : {}),
      ...(canClean
        ? { onCleanPreview: (n: string) => cleanPreview(n), onCleanExecute: (n: string) => cleanExecute(n) }
        : {}),
      onApplied: () => {
        void fetchMetricsList()
          .then((res) => refreshMetricRow(name, res.metrics))
          .catch(() => undefined);
      },
    });
    page = { kind: 'metric', handle };
    showPage();
  }

  function openIncident(id: string, push = true): void {
    if (!closeEditorIfAllowed() || !leavePage()) return;
    writeAddress({ incident: id, metric: null, tab: null, view: null }, push);
    const el = buildIncidentPage(id, {
      loadDetail: (i) => fetchEvent(i, state.windowPreset),
      loadDeviation: (i) => fetchDeviation(i, state.windowPreset),
      loadGroups: async () => (await fetchAlertGroups(state.windowPreset, false)).groups,
      onBack: () => goTo('incidents'),
      onOpenMetric: (n) => openMetric(n),
      onOpenIncident: (i) => openIncident(i),
      ...(canEdit
        ? {
            canJoinFamily: (m: string) => {
              const bm = metricsList.find((x) => x.name === m);
              return !!bm && !bm.measure;
            },
            onAddToFamily: (m: string, measure: string) => {
              pendingFamily = { metric: m, measure };
              openMetric(m, 'settings');
            },
          }
        : {}),
    });
    page = { kind: 'incident', id, el };
    showPage();
  }

  /** "Add to this family" on an incident page: the next Settings editor for that metric starts with it. */
  let pendingFamily: { metric: string; measure: string } | null = null;

  /** The Settings tab's editor: the same Builder + YAML, mounted in the tab. */
  async function mountInlineEditor(
    host: HTMLElement,
    name: string,
  ): Promise<{ requestClose(): boolean; close(): void } | null> {
    host.innerHTML = '<div class="dtk-inc-muted">Loading the config…</div>';
    let src;
    try {
      src = await fetchMetricSource(name);
    } catch (e) {
      host.innerHTML = `<div class="dtk-ui-banner">${esc((e as Error).message)}</div>`;
      return null;
    }
    if (!host.isConnected) return null;
    host.innerHTML = '';
    // "Add to this family": prefill lineage when the file declares none (never overwrite one)
    const join = pendingFamily && pendingFamily.metric === name ? pendingFamily : null;
    pendingFamily = null;
    let text = src.text;
    let data = src.data ?? null;
    let joined = false;
    if (join && data && !('lineage' in data) && !/^lineage\s*:/m.test(text)) {
      data = { ...data, lineage: { measure: join.measure } };
      text = `${text.replace(/\s*$/, '')}\nlineage:\n  measure: ${join.measure}\n`;
      joined = true;
      const note = document.createElement('div');
      note.className = 'dtk-mp-note';
      note.innerHTML =
        `Added <span class="mono">lineage: measure: ${esc(join.measure)}</span> below. Review it, then ` +
        (configMode === 'pr' ? 'save to open a pull request.' : 'save to write the file.');
      host.appendChild(note);
    }
    const handle = openMetricEditor(
      root,
      {
        mode: 'edit',
        name: src.name,
        file: src.file,
        text,
        digest: src.digest,
        data,
        parseError: src.parse_error ?? null,
        meta: formMeta,
        proposal: configMode,
        canDelete,
        inline: host,
        dirty: joined,
      },
      {
        onSaved: (res, mode) => {
          onEditorSaved(res, mode);
          if (res.pull_request || page.kind !== 'metric') return;
          if (res.name === page.handle.name) {
            page.handle.reload(); // the editor re-reads the saved file (a fresh digest)
          } else {
            // renamed: the page follows the new name
            page.handle.leave(true);
            page = { kind: 'place' };
            openMetric(res.name, 'settings', false);
          }
        },
        onDeleted: (res) => {
          onEditorDeleted(res);
          if (res.pull_request || page.kind !== 'metric') return;
          page.handle.leave(true);
          page = { kind: 'place' };
          goTo('overview');
        },
        onClose: () => undefined,
      },
    );
    return handle;
  }

  /** Back / Forward between pages: the address is the truth. */
  function route(push: boolean): void {
    const q = new URLSearchParams(location.search);
    const metric = q.get('metric');
    const incident = q.get('incident');
    if (metric && metricsList.some((m) => m.name === metric)) {
      openMetric(metric, metricTabFrom(q.get('tab')), push);
    } else if (incident) {
      openIncident(incident, push);
    } else if (page.kind !== 'place') {
      if (!leavePage()) return;
      view = placeFromQuery(q.get('view'), places);
      ensureViewData(view);
      showPage();
    }
  }
  window.addEventListener('popstate', () => route(false));

  // ---- metric editor overlay (create / edit / delete) -------------------------
  /**
   * Confirm-guarded close of any open editor. Returns false when the user
   * chose to keep their unsaved edits — navigation to another overlay must
   * abort then, so a programmatic close can never silently discard a dirty
   * editor (Esc/backdrop/✕ already prompt inside the editor itself).
   */
  function closeEditorIfAllowed(): boolean {
    if (!editorHandle) return true;
    return editorHandle.requestClose(); // its onClose nulls editorHandle
  }

  function openMetricEditorCreate(): void {
    if (!closeEditorIfAllowed()) return;
    editorHandle = openMetricEditor(
      root,
      { mode: 'create', text: NEW_METRIC_TEMPLATE, meta: formMeta, proposal: configMode },
      {
        onSaved: (res, mode) => onEditorSaved(res, mode),
        onDeleted: () => {}, // unreachable in create mode (no delete button)
        onClose: () => {
          editorHandle = null;
        },
      },
    );
  }

  function onEditorSaved(res: MetricMutationResponse, mode: EditorMode): void {
    if (res.pull_request) {
      // Nothing is live yet: the change waits in a pull request on the config repository.
      toast(root, 'info', `Pull request opened: ${res.pull_request}. Nothing changes until it is merged.`);
      if (canAudit) auState.data = null;
      return;
    }
    toast(root, 'info', `Metric '${res.name}' ${mode === 'create' ? 'created' : 'saved'}.`);
    if (res.note) toast(root, 'info', res.note);
    if (mode === 'create' && writable) {
      // Kick off the guided tail of the flow: load real data, then tune on it.
      state.nextSteps = { metric: res.name, jobId: null, phase: 'idle' };
      paintNextSteps();
    }
    // A plain edit changes at most its own row — refresh just that one instead
    // of flashing the whole table back to pending and re-fetching every
    // metric's stats. Create/rename/delete change the list's shape, so they
    // keep the full reload.
    if (mode === 'edit' && !res.renamed_from) {
      refreshMetricRow(res.name, res.metrics);
    } else {
      applyMetricsList(res.metrics);
    }
  }

  function onEditorDeleted(res: MetricMutationResponse): void {
    if (res.pull_request) {
      toast(root, 'info', `Pull request opened to delete '${res.name}': ${res.pull_request}. It keeps running until merged.`);
      return;
    }
    toast(root, 'info', `Metric '${res.name}' deleted (archived).`);
    if (res.note) toast(root, 'info', res.note);
    applyMetricsList(res.metrics);
  }

  /** Re-sync the session metric list after a create/update/delete, then reload. */
  function applyMetricsList(entries: BootMetric[]): void {
    metricsList = entries;
    runPanel.refreshOptions();
    void loadOverview();
  }

  /**
   * Refresh a single row after an in-place edit: adopt the refreshed session
   * list (interval/tags/enabled may have changed), set just that row pending,
   * and re-fetch its stats. Any full reload that starts meanwhile (window
   * change, manual refresh) supersedes this via the shared generation counter.
   */
  function refreshMetricRow(name: string, entries: BootMetric[]): void {
    metricsList = entries;
    runPanel.refreshOptions();
    const bm = entries.find((m) => m.name === name);
    const idx = state.metrics.findIndex((m) => m.name === name);
    if (!bm || idx === -1) {
      void loadOverview(); // row not present — fall back to the full reload
      return;
    }
    const generation = loadGeneration;
    state.metrics[idx] = buildPendingRow(bm);
    renderContent();
    fetchMetricStats(name, state.windowPreset)
      .then((row) => {
        if (generation !== loadGeneration) return; // superseded by a full reload
        row.pending = false;
        const i = state.metrics.findIndex((m) => m.name === name);
        if (i !== -1) state.metrics[i] = row;
        renderContent();
      })
      .catch((e: Error) => {
        if (generation !== loadGeneration) return;
        const i = state.metrics.findIndex((m) => m.name === name);
        if (i !== -1) state.metrics[i] = { ...buildPendingRow(bm), pending: false, error: e.message };
        renderContent();
      });
  }

  // ---- run panel + jobs drawer -----------------------------------------------
  const runPanel: RunPanelHandle = buildRunPanel(root, {
    submitRun: (req: RunRequestDraft) => void submitRun(req),
    submitAutotune: writable ? (req) => void submitAutotune(req) : undefined,
    submitUnlock: canUnlock ? (req) => void submitUnlock(req) : undefined,
    flags: writable,
    alertBlocked: canUnlock ? undefined : 'Sending alerts needs the operator role',
    getSelectOptions: selectOptions,
    isPipelineBusy: pipelineBusy,
  });

  const jobsDrawer: JobsDrawerHandle = buildJobsDrawer(root, {
    onFollow: (jobId: string) => followJob(jobId),
    onStop: canRun ? (jobId: string) => void stopJob(jobId) : undefined,
  });

  function openRunPanel(prefillSelect?: string): void {
    jobsDrawer.close();
    runPanel.refreshOptions();
    runPanel.refreshBusyState();
    runPanel.open(prefillSelect);
  }

  function openJobsDrawer(): void {
    runPanel.close();
    jobsDrawer.render(state.jobs, Date.now(), state.followedJobId);
    jobsDrawer.open();
    ensureJobsPolling();
  }

  // ---- job spawning + tracking ------------------------------------------------
  function trackSpawnedJob(kind: JobKind, label: string, jobId: string, url: string | null): void {
    const placeholder: JobSnapshot = {
      id: jobId,
      kind,
      label,
      status: 'running',
      returncode: null,
      url,
      started_at: Date.now(),
      finished_at: null,
    };
    state.jobs = [placeholder, ...state.jobs.filter((j) => j.id !== jobId)];
    renderJobsUi();
    ensureJobsPolling();
    void refreshJobs();
  }

  // In-flight guards: a double-click (or a click in each of two open panels)
  // must not fire a second POST while the first is still in flight. The server
  // enforces this too (atomic pipeline gate, per-metric tune dedup) — these
  // guards just keep the honest path quiet instead of surfacing a 400 toast.
  let pipelineSubmitPending = false;

  async function submitRun(req: RunRequestDraft): Promise<void> {
    if (pipelineSubmitPending) return;
    pipelineSubmitPending = true;
    try {
      const res = await postRun(req);
      trackSpawnedJob('run', `run --select ${req.select}`, res.job_id, null);
      followJob(res.job_id);
    } catch (e) {
      toast(root, 'error', (e as Error).message);
    } finally {
      pipelineSubmitPending = false;
    }
  }

  async function submitAutotune(req: { select: string; from: string | null; to: string | null }): Promise<void> {
    if (pipelineSubmitPending) return;
    pipelineSubmitPending = true;
    try {
      const res = await postAutotune(req);
      trackSpawnedJob('autotune', `autotune --select ${req.select}`, res.job_id, null);
      followJob(res.job_id);
    } catch (e) {
      toast(root, 'error', (e as Error).message);
    } finally {
      pipelineSubmitPending = false;
    }
  }

  async function submitUnlock(req: { select: string }): Promise<void> {
    if (pipelineSubmitPending) return;
    pipelineSubmitPending = true;
    try {
      const res = await postUnlock(req);
      trackSpawnedJob('unlock', `unlock --select ${req.select}`, res.job_id, null);
      followJob(res.job_id);
    } catch (e) {
      toast(root, 'error', (e as Error).message);
    } finally {
      pipelineSubmitPending = false;
    }
  }

  /**
   * The confirm-strip seed for the detail overlay's "Clean stale" action.
   * Resolves `null` (after toasting why) when there is nothing to confirm:
   * nothing stale, a pipeline job already running, or a fetch error.
   */
  async function cleanPreview(metric: string): Promise<CleanPreviewResponse | null> {
    const busy = pipelineBusy();
    if (busy.busy) {
      toast(root, 'error', busy.reason);
      return null;
    }
    try {
      const p = await fetchCleanPreview(metric);
      if (p.stale_detectors.length === 0 && p.stale_alert_states.length === 0) {
        toast(root, 'info', `Nothing stale for '${metric}' — stored data matches the current config.`);
        return null;
      }
      return p;
    } catch (e) {
      toast(root, 'error', (e as Error).message);
      return null;
    }
  }

  /** Poll a freshly spawned job until it leaves 'running'; true = exit 0. */
  async function waitForJob(jobId: string, timeoutMs = 300_000): Promise<boolean> {
    const deadline = Date.now() + timeoutMs;
    for (;;) {
      let detail;
      try {
        detail = await fetchJobDetail(jobId, 0);
      } catch {
        // A transient poll failure must not read as job failure — the job may
        // well succeed. Keep retrying until the deadline.
        if (Date.now() >= deadline) {
          throw new Error('lost track of the job — follow it in the jobs drawer');
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        continue;
      }
      if (detail.status !== 'running') return detail.status === 'done';
      if (Date.now() >= deadline) {
        throw new Error('the job is still running — follow it in the jobs drawer');
      }
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }
  }

  /**
   * Spawn `dtk clean --select <metric> --execute` and wait for it (the delete
   * is seconds, not a pipeline run) so the detail overlay can reload its
   * report right after; the row's stats re-fetch drops the stale chip.
   */
  async function cleanExecute(metric: string): Promise<boolean> {
    if (pipelineSubmitPending) return false;
    pipelineSubmitPending = true;
    let jobId: string;
    try {
      const res = await postClean({ metric });
      jobId = res.job_id;
      trackSpawnedJob('clean', `clean --select ${metric}`, jobId, null);
    } catch (e) {
      toast(root, 'error', (e as Error).message);
      return false;
    } finally {
      pipelineSubmitPending = false;
    }
    try {
      const ok = await waitForJob(jobId);
      if (ok) {
        toast(root, 'info', `Stale data for '${metric}' removed.`);
        // Reload the LIVE detail overlay (if still open for this metric, even
        // after a close/re-open) so only current-config series remain, and
        // refresh the row so its stale chip clears.
        refreshMetricRow(metric, metricsList);
      } else {
        toast(root, 'error', `clean --select ${metric} failed — see the jobs drawer for the log.`);
      }
      void refreshJobs();
      return ok;
    } catch (e) {
      toast(root, 'error', (e as Error).message);
      return false;
    }
  }

  async function stopJob(jobId: string): Promise<void> {
    try {
      await postStopJob(jobId);
      toast(root, 'info', 'Stop requested.');
      void refreshJobs();
    } catch (e) {
      toast(root, 'error', (e as Error).message);
    }
  }

  function followJob(jobId: string): void {
    state.followedJobId = jobId;
    state.followOffset = 0;
    openRunPanel();
    runPanel.resetLog();
    startJobDetailPoll(jobId);
  }

  // ---- polling: /api/jobs every 2s while the drawer is open or a job runs ---
  function renderJobsUi(): void {
    updateJobsChip();
    jobsDrawer.render(state.jobs, Date.now(), state.followedJobId);
    runPanel.refreshBusyState();
    syncNextStepsFromJobs();
    if (view === 'activity') renderContent();
  }

  async function refreshJobs(): Promise<void> {
    try {
      const data = await fetchJobs();
      state.jobs = data.jobs;
    } catch {
      // transient — the next tick (or the next spawn) will retry
    }
    renderJobsUi();
  }

  function ensureJobsPolling(): void {
    if (jobsPollHandle !== undefined) return;
    const tick = (): void => {
      void refreshJobs().then(() => {
        const keepGoing =
          jobsDrawer.isOpen() || view === 'activity' || state.jobs.some((j) => j.status === 'running');
        jobsPollHandle = keepGoing ? window.setTimeout(tick, 2000) : undefined;
      });
    };
    jobsPollHandle = window.setTimeout(tick, 2000);
  }

  // ---- polling: /api/job/<id>?offset= every 1s for the followed job ---------
  function stopJobDetailPoll(): void {
    if (jobDetailHandle !== undefined) {
      window.clearTimeout(jobDetailHandle);
      jobDetailHandle = undefined;
    }
  }

  function startJobDetailPoll(jobId: string): void {
    stopJobDetailPoll();
    const tick = (): void => {
      fetchJobDetail(jobId, state.followOffset)
        .then((detail) => {
          if (state.followedJobId !== jobId) return; // a different job is now followed
          runPanel.appendLog(detail.lines);
          state.followOffset = detail.next_offset;
          if (detail.status !== 'running') {
            runPanel.setLogStatus(detail.status, detail.returncode);
            jobDetailHandle = undefined;
            void refreshJobs();
            return;
          }
          jobDetailHandle = window.setTimeout(tick, 1000);
        })
        .catch((e: Error) => {
          toast(root, 'error', `job ${jobId}: ${e.message}`);
          jobDetailHandle = undefined;
        });
    };
    jobDetailHandle = window.setTimeout(tick, 0);
  }

  // ---- overview load: incremental, per-metric --------------------------------
  //
  // The page used to fetch one monolithic `/api/overview` covering every
  // metric's stats in a single request; on a production-sized project that
  // read is serialized on one DB connection and can take minutes, long
  // enough for the browser to abort it — an endless "Loading overview…"
  // followed by "Failed to fetch". Instead: render every row immediately as
  // `pending` (boot metadata is enough for name/dir/file/tags/interval/
  // enabled), then fetch each metric's stats individually through a small
  // concurrency pool, patching rows in place as they land so the table, tiles
  // and tag rollup all fill in progressively instead of blocking on the
  // slowest metric.
  //
  // A `generation` counter guards against a window change or manual refresh
  // racing an in-flight load: every call bumps it, and any pool worker whose
  // captured generation no longer matches the live one silently stops (its
  // in-flight response is applied nowhere).
  let loadGeneration = 0;
  let overviewTimer: ReturnType<typeof setTimeout> | undefined;
  let overviewCacheDown = false;
  // the window the cached overview's poll is following (null: none running)
  let cachedPollWindow: string | null = null;

  async function loadOverview(soft = false, only: Set<string> | null = null): Promise<void> {
    if (platform?.overview && !overviewCacheDown) {
      // the cache's own poll already follows the pipeline: a live tick adds nothing
      if (soft && cachedPollWindow === state.windowPreset) return;
      clearTimeout(overviewTimer);
      return loadCachedOverview();
    }
    clearTimeout(overviewTimer);
    const generation = ++loadGeneration;
    const windowPreset = state.windowPreset;
    // Snapshot the current metric list — `metricsList` is only ever reassigned
    // wholesale (via `applyMetricsList`, which itself calls `loadOverview`
    // again with a fresh generation), so one invocation stays consistent.
    const metrics = metricsList;

    // a soft reload (the live range's minute tick) keeps the rows until new ones land;
    // any other reload keeps each row's last values on screen, dimmed, instead of blanking it
    if (!soft || state.metrics.length !== metrics.length) {
      const before = new Map(state.metrics.map((m) => [m.name, m]));
      state.metrics = metrics.map((bm) => {
        const old = before.get(bm.name);
        return old && !old.pending && !old.error ? { ...old, refreshing: true } : buildPendingRow(bm);
      });
      setLoadProgress(0, metrics.length);
      renderContent();
    }
    refreshBtn.classList.add('spinning');

    if (metrics.length === 0) {
      refreshBtn.classList.remove('spinning');
      setLoadProgress(0, 0);
      return;
    }

    // a soft reload may re-read only the metrics whose pipeline stamp moved
    const queue = soft && only ? metrics.filter((m) => only.has(m.name)) : [...metrics];
    const total = queue.length;
    let landedCount = 0;

    async function worker(): Promise<void> {
      for (;;) {
        if (generation !== loadGeneration) return; // superseded — stop pulling work
        const bm = queue.shift();
        if (!bm) return;
        let row: OverviewMetric;
        try {
          row = await fetchMetricStats(bm.name, windowPreset);
          row.pending = false;
        } catch (e) {
          // A failed per-metric fetch degrades to that one row's error
          // treatment (table.ts renders the red glyph + tooltip) and never
          // blocks the rest of the pool.
          row = { ...buildPendingRow(bm), pending: false, error: (e as Error).message };
        }
        if (generation !== loadGeneration) return; // this load was superseded meanwhile
        const idx = state.metrics.findIndex((m) => m.name === bm.name);
        if (idx !== -1) state.metrics[idx] = row;
        landedCount++;
        setLoadProgress(landedCount, total);
        renderContent();
      }
    }

    const workerCount = Math.min(STATS_CONCURRENCY, Math.max(total, 1));
    await Promise.all(Array.from({ length: workerCount }, () => worker()));

    if (generation === loadGeneration) {
      refreshBtn.classList.remove('spinning');
      setLoadProgress(landedCount, total);
      runPanel.refreshOptions();
    }
  }

  // ---- overview load from the server's cache (dtk serve --overview-refresh) ----
  //
  // RFC 0001 4b·2: the server keeps every row warm, so one request paints the
  // whole table at once (rows it hasn't built yet stay `pending`). The page then
  // asks only for what changed since its cursor — quickly while rows are still
  // pending, at the server's refresh pace after — and patches those rows in place.
  // A hidden tab skips its turn. The generation counter retires the poll on a
  // window change or a manual refresh, exactly as in the per-metric path.
  async function loadCachedOverview(): Promise<void> {
    const generation = ++loadGeneration;
    const windowPreset = state.windowPreset;
    cachedPollWindow = windowPreset;
    // keep each row's last values on screen, dimmed, until the snapshot replaces them
    const before = new Map(state.metrics.map((m) => [m.name, m]));
    state.metrics = metricsList.map((bm) => {
      const old = before.get(bm.name);
      return old && !old.pending && !old.error ? { ...old, refreshing: true } : buildPendingRow(bm);
    });
    refreshBtn.classList.add('spinning');
    renderContent();
    let cursor: number | undefined;

    const schedule = (ms: number): void => {
      if (generation !== loadGeneration) return;
      overviewTimer = setTimeout(() => void tick(), ms);
    };

    async function tick(): Promise<void> {
      if (generation !== loadGeneration) return;
      if (cursor !== undefined && document.hidden) {
        schedule(5000);
        return;
      }
      let snap;
      try {
        snap = await fetchOverview(windowPreset, cursor);
      } catch (e) {
        if (generation !== loadGeneration) return;
        if (cursor === undefined) {
          // The very first read failed: fall back to loading row by row.
          overviewCacheDown = true;
          cachedPollWindow = null;
          toast(root, 'error', `Overview cache unavailable: ${(e as Error).message}`);
          void loadOverview();
          return;
        }
        schedule(15000);
        return;
      }
      if (generation !== loadGeneration) return;
      let changed = false;
      const patch = (name: string, row: OverviewMetric): void => {
        const idx = state.metrics.findIndex((m) => m.name === name);
        if (idx !== -1) {
          state.metrics[idx] = row;
          changed = true;
        }
      };
      for (const row of snap.rows) patch(row.name, { ...row, pending: false });
      for (const [name, message] of Object.entries(snap.errors)) {
        const bm = metricsList.find((m) => m.name === name);
        if (bm) patch(name, { ...buildPendingRow(bm), pending: false, error: message });
      }
      cursor = snap.cursor;
      setLoadProgress(snap.metrics - snap.pending.length, snap.metrics);
      if (snap.complete) refreshBtn.classList.remove('spinning');
      if (changed) renderContent();
      schedule(snap.complete ? Math.max(1, snap.refresh_seconds) * 1000 : 1500);
    }

    await tick();
    if (generation === loadGeneration) runPanel.refreshOptions();
  }

  // ---- incidents load: the window's events and the alert groups that delivered them ----
  let incidentsGeneration = 0;

  async function loadIncidents(): Promise<void> {
    const generation = ++incidentsGeneration;
    incState.loading = true;
    incState.error = null;
    incState.expanded.clear();
    incState.details.clear();
    if (view === 'incidents') renderContent();
    try {
      const [events, groups] = await Promise.all([
        fetchEvents(state.windowPreset, { multiMetric: false, includeUnalerted: incState.showBlips }),
        // groups only mark what was sent: a project without grouping (or an old
        // server) still lists its incidents
        fetchAlertGroups(state.windowPreset, false).catch(() => null),
      ]);
      if (generation !== incidentsGeneration) return;
      incState.events = events;
      incState.groups = groups;
    } catch (e) {
      if (generation !== incidentsGeneration) return;
      incState.events = null;
      incState.error = (e as Error).message;
    } finally {
      if (generation === incidentsGeneration) {
        incState.loading = false;
        if (view === 'incidents') renderContent();
      }
    }
  }

  let auditGeneration = 0;
  async function loadAudit(): Promise<void> {
    const generation = ++auditGeneration;
    auState.loading = true;
    auState.error = null;
    if (view === 'activity') renderContent();
    try {
      const data = await fetchAudit();
      if (generation !== auditGeneration) return;
      auState.data = data;
    } catch (e) {
      if (generation !== auditGeneration) return;
      auState.data = null;
      auState.error = (e as Error).message;
    } finally {
      if (generation === auditGeneration) {
        auState.loading = false;
        if (view === 'activity') renderContent();
      }
    }
  }

  let relationsGeneration = 0;
  async function loadRelations(derived: boolean): Promise<void> {
    const generation = ++relationsGeneration;
    if (derived) relState.derivedLoading = true;
    else relState.loading = true;
    relState.error = null;
    if (view === 'relations') renderContent();
    try {
      const data = await fetchRelations(derived);
      if (generation !== relationsGeneration) return;
      relState.data = data;
    } catch (e) {
      if (generation !== relationsGeneration) return;
      if (derived && relState.data) toast(root, 'error', (e as Error).message);
      else relState.error = (e as Error).message;
    } finally {
      if (generation === relationsGeneration) {
        relState.loading = false;
        relState.derivedLoading = false;
        if (view === 'relations') renderContent();
      }
    }
  }

  // ---- boot ---------------------------------------------------------------
  renderContent();
  runPanel.refreshOptions();
  ensureViewData(view);
  // `?metric=<name>` (the link an alert carries — project `web_url`) opens that
  // metric's page; `?incident=<id>` an incident's.
  route(false);
  void loadOverview();
  if (canRun) void refreshJobs();
}

(window as unknown as { __DTK_UI__: DtkUiGlobal }).__DTK_UI__ = { render };

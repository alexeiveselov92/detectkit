// The metric page (RFC 0004 phase 3): one metric, five tabs.
//
// `?metric=<name>&tab=chart|tune|settings|incidents|history` — the link an alert
// carries (`<web_url>/ui/<project>?metric=<name>`) lands on its Chart tab.
//
// - **Chart**: four tiles (now and its expected range, alerts, time in alert, how it
//   is watched), the report chart mounted in the page (the `dtk run --report`
//   renderer, unchanged, its view bound to the page range — the history loaded is
//   wider than the range, so zooming out never waits), then Related metrics and
//   How it is watched.
// - **Tune**: the `dtk tune` cockpit, mounted in the tab (its Apply writes in place
//   and the page keeps tuning).
// - **Settings**: the Builder + YAML editor, inline (read-only YAML for a viewer who
//   can't edit).
// - **Incidents**: the incidents this metric took part in, in the range.
// - **History**: archived config versions, incident labels, autotune runs.

import { renderReport, type ReportHandle } from '../report/report';
import type { ReportPayload } from '../report/payload';
import { renderTune } from '../report/tune';
import {
  fetchEvents,
  fetchHistory,
  fetchHistoryFile,
  fetchMetricText,
  fetchRelated,
  fetchReportEvents,
  fetchReportPayload,
  fetchTunePayload,
  fetchAlertGroups,
} from './api';
import { relatedHtml } from './detail';
import { esc, fmtAgo, fmtPct, fmtPerWeek, fmtStamp } from './format';
import { buildIncidentsView, newIncidentsState } from './incidents';
import { buildReadOnlyMetricForm } from './metric-form';
import { bounds, isLive, readableSeconds, windowText, type TimeRange } from './range';
import { statusCell } from './table';
import type {
  BootMetric,
  CleanPreviewResponse,
  FormMeta,
  MetricHistoryResponse,
  OverviewMetric,
  WatchSummary,
} from './payload';

export const METRIC_TABS = ['chart', 'tune', 'settings', 'incidents', 'history'] as const;
export type MetricTab = (typeof METRIC_TABS)[number];
const TAB_LABEL: Record<MetricTab, string> = {
  chart: 'Chart',
  tune: 'Tune',
  settings: 'Settings',
  incidents: 'Incidents',
  history: 'History',
};

export function metricTabFrom(value: string | null): MetricTab {
  return METRIC_TABS.includes(value as MetricTab) ? (value as MetricTab) : 'chart';
}

export interface MetricPageDeps {
  name: string;
  tab: MetricTab;
  boot(): BootMetric | undefined;
  row(): OverviewMetric | undefined;
  /** Every boot metric, for the family sentence. */
  all(): BootMetric[];
  range(): TimeRange;
  /** The user zoomed or panned the chart: the page range follows (no reload of the chart). */
  onRange(r: TimeRange): void;
  onTab(tab: MetricTab): void;
  onBack(): void;
  onOpenMetric(name: string): void;
  onOpenIncident(id: string): void;
  onRun?(name: string): void;
  /** `dtk serve`: the tune page's base URL for this metric (its `?payload=1` is the tab's data). */
  platformTuneUrl: string | null;
  /** Mount the editor inline in *host*; resolves the handle (or null when it couldn't open). */
  mountEditor?(host: HTMLElement, name: string): Promise<{ requestClose(): boolean; close(): void } | null>;
  onCleanPreview?(name: string): Promise<CleanPreviewResponse | null>;
  onCleanExecute?(name: string): Promise<boolean>;
  /** A tune Apply wrote the file: refresh the list and the row. */
  onApplied(): void;
  /** Channel and profile names for the read-only Builder view (no secrets). */
  formMeta?: FormMeta;
}

export interface MetricPageHandle {
  /** The heading (back link, name, status, actions): the place bar shows it. */
  head: HTMLElement;
  el: HTMLElement;
  name: string;
  tab(): MetricTab;
  setTab(tab: MetricTab): void;
  /** The stats row landed or changed: repaint the tiles and the status. */
  setRow(): void;
  /** The page range moved: move the chart's view, reloading only past the loaded history. */
  setRange(r: TimeRange): void;
  /** Leave the page; false when an editor with unsaved edits asked to stay (unless forced). */
  leave(force?: boolean): boolean;
  /** Re-mount the current tab (after a save: the editor re-reads the file). */
  reload(): void;
}

/** The history to load for a range: three times as long, so zooming out is instant. */
function widened(r: TimeRange, now = Date.now()): TimeRange {
  if (r.kind === 'all') return r;
  if (r.kind === 'last') return { kind: 'last', seconds: r.seconds * 3 };
  const end = r.end ?? now;
  const span = Math.max(end - r.start, 60_000);
  const wideEnd = r.end === null || end + span >= now ? null : end + span;
  return { kind: 'abs', start: r.start - span, end: wideEnd };
}

function fmtValue(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  const a = Math.abs(v);
  if (a >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e4) return `${(v / 1e3).toFixed(1)}k`;
  if (a >= 100) return v.toFixed(0);
  if (a >= 1) return v.toFixed(2);
  return v.toPrecision(3);
}

function tile(label: string, value: string, sub: string, tone = ''): string {
  return (
    `<div class="dtk-mp-tile${tone ? ` ${tone}` : ''}"><div class="dtk-mp-tile-k">${esc(label)}</div>` +
    `<div class="dtk-mp-tile-v">${value}</div><div class="dtk-mp-tile-s">${sub}</div></div>`
  );
}

function watchHtml(watch: WatchSummary | undefined): string {
  if (!watch || !watch.lines.length) return '<p class="dtk-inc-muted">Open Settings for the full config.</p>';
  return (
    `<dl class="dtk-ui-watch">` +
    watch.lines
      .map(
        (l) =>
          `<div class="dtk-ui-watchline"><dt>${esc(l.key)}</dt><dd>${esc(l.text)}` +
          `<span class="dtk-ui-watchcfg">${esc(l.cfg)}</span></dd></div>`,
      )
      .join('') +
    `</dl>`
  );
}

export function buildMetricPage(deps: MetricPageDeps): MetricPageHandle {
  const name = deps.name;
  let tab: MetricTab = deps.tab;
  let teardown: (() => void) | null = null;
  let editor: { requestClose(): boolean; close(): void } | null = null;

  // ---- heading ----------------------------------------------------------------
  const head = document.createElement('div');
  head.className = 'dtk-mp-head';
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'dtk-back';
  back.textContent = '← All metrics';
  back.onclick = (): void => deps.onBack();
  const titleRow = document.createElement('div');
  titleRow.className = 'dtk-mp-titlerow';
  const h1 = document.createElement('h1');
  h1.className = 'dtk-mp-title';
  h1.textContent = name;
  const status = document.createElement('span');
  status.className = 'dtk-mp-status';
  titleRow.append(h1, status);
  if (deps.onRun) {
    const run = document.createElement('button');
    run.type = 'button';
    run.className = 'dtk-ui-runbtn dtk-mp-run';
    run.textContent = 'Run this metric';
    run.onclick = (): void => deps.onRun?.(name);
    titleRow.appendChild(run);
  }
  const desc = document.createElement('p');
  desc.className = 'dtk-mp-desc';
  head.append(back, titleRow, desc);

  // ---- body: tabs + panel -------------------------------------------------------
  const el = document.createElement('div');
  el.className = 'dtk-mp';
  const tabs = document.createElement('div');
  tabs.className = 'dtk-mp-tabs';
  tabs.setAttribute('role', 'tablist');
  for (const t of METRIC_TABS) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'dtk-mp-tab';
    b.dataset.tab = t;
    b.setAttribute('role', 'tab');
    b.textContent = TAB_LABEL[t];
    b.onclick = (): void => {
      if (t !== tab) setTab(t);
    };
    tabs.appendChild(b);
  }
  const panel = document.createElement('div');
  panel.className = 'dtk-mp-panel';
  el.append(tabs, panel);

  function paintHead(): void {
    const row = deps.row();
    const bm = deps.boot();
    status.innerHTML = row && !row.pending ? statusCell({ ...row, quality: null }) : '';
    const parts: string[] = [];
    if (bm?.description) parts.push(esc(/[.!?]$/.test(bm.description.trim()) ? bm.description.trim() : `${bm.description.trim()}.`));
    if (bm?.measure) {
      const others = deps.all().filter((m) => m.measure === bm.measure && m.name !== name).length;
      parts.push(
        `Part of <code>${esc(bm.measure)}</code>${others ? ` with ${others} other metric${others === 1 ? '' : 's'}` : ''}.`,
      );
    }
    if (bm?.watch) parts.push(`<span class="dtk-inc-muted">${esc(bm.watch.short)}</span>`);
    desc.innerHTML = parts.join(' ');
    desc.hidden = parts.length === 0;
  }

  // ---- Chart ------------------------------------------------------------------
  let report: ReportHandle | null = null;
  let loaded: ReportPayload | null = null;
  let loadedRange: TimeRange | null = null;
  let chartGen = 0;
  let tilesEl: HTMLElement | null = null;

  function paintTiles(): void {
    if (!tilesEl) return;
    const row = deps.row();
    const bm = deps.boot();
    let now = tile('Now', '—', 'waiting for data');
    if (loaded && loaded.points.length) {
      const last = [...loaded.points].reverse().find((p) => p.v !== null);
      // Every detector's reading at the newest point: the range comes from the first
      // one with a two-sided band (a one-sided manual floor listed first used to hide
      // the MAD band behind "no expected range stored"), else a one-sided limit.
      const at = last
        ? loaded.detectors
            .map((d) => d.points.find((p) => p.t === last.t))
            .filter((p): p is NonNullable<typeof p> => p !== undefined)
        : [];
      const two = at.find((p) => p.lo !== null && p.hi !== null);
      const one = at.find((p) => p.lo !== null || p.hi !== null);
      const range = two
        ? `expected ${fmtValue(two.lo)} – ${fmtValue(two.hi)}`
        : one
          ? one.lo !== null
            ? `expected ≥ ${fmtValue(one.lo)}`
            : `expected ≤ ${fmtValue(one.hi)}`
          : 'no expected range stored';
      const out = at.some((p) => p.a === 1);
      now = tile(
        'Now',
        `<span class="mono">${esc(fmtValue(last?.v))}</span>`,
        `${esc(range)}${last ? ` · ${esc(fmtAgo(Date.now(), last.t))}` : ''}`,
        out ? 'bad' : '',
      );
    }
    const pending = !row || row.pending;
    const alerts = pending
      ? tile('Alerts', '···', 'in the range')
      : tile(
          'Alerts',
          `<span class="mono">${row.alerts.anomaly}</span>`,
          row.alerts.per_week != null ? `in the range · ${esc(fmtPerWeek(row.alerts.per_week))}` : 'in the range',
          row.alerts.open ? 'bad' : '',
        );
    const inAlert = pending
      ? tile('Time in alert', '···', '')
      : tile(
          'Time in alert',
          `<span class="mono">${esc(fmtPct(row.time_in_alert ?? null))}</span>`,
          row.longest_quiet_days != null ? `longest quiet ${row.longest_quiet_days.toFixed(1)} days` : '',
        );
    const rule = bm?.watch?.lines.find((l) => l.key === 'Alerts when')?.text ?? 'no alerting';
    const det = tile(
      'Watched by',
      `<span class="mono">${esc(bm?.watch?.short ?? (row?.detectors.join(' + ') || '—'))}</span>`,
      esc(rule),
      'small',
    );
    tilesEl.innerHTML = now + alerts + inAlert + det;
    tilesEl.classList.toggle('dtk-mp-refreshing', !!row?.refreshing);
  }

  function viewOf(r: TimeRange): [number, number] | null {
    const b = bounds(r);
    return b ? [b[0], b[1]] : null;
  }

  function fits(r: TimeRange): boolean {
    if (!loaded || !loadedRange) return false;
    if (loadedRange.kind === 'all') return true;
    const b = bounds(r);
    const lb = bounds(loadedRange);
    if (!b || !lb) return false;
    return b[0] >= lb[0] - 1000 && b[1] <= lb[1] + 60_000;
  }

  async function loadChart(host: HTMLElement): Promise<void> {
    const gen = ++chartGen;
    const r = deps.range();
    const wide = widened(r);
    if (report) {
      // a wider range: keep the drawn chart in view, marked as loading, until the new one lands
      host.classList.add('dtk-mp-reloading');
    } else {
      host.innerHTML = '<div class="dtk-inc-muted dtk-mp-loading">Loading the chart…</div>';
    }
    try {
      const payload = await fetchReportPayload(name, windowText(wide));
      if (gen !== chartGen || !host.isConnected) return;
      host.classList.remove('dtk-mp-reloading');
      loaded = payload;
      loadedRange = wide;
      host.innerHTML = '';
      report?.destroy();
      if (!payload.points.length) {
        host.innerHTML =
          '<div class="dtk-ui-empty">No data in this range yet. Run the pipeline’s load step, or widen the range.</div>';
        report = null;
      } else {
        const mount = document.createElement('div');
        host.appendChild(mount);
        report = renderReport(payload, mount, {
          embedded: true,
          view: viewOf(r),
          onView: (a0, b0) => {
            // a zoom or pan stays inside what is loaded: it never sets off a wider load
            // (each load is three times the range, so a zoomed-out view would cascade)
            const lb = bounds(wide);
            const a = lb ? Math.max(a0, lb[0]) : a0;
            const b = lb ? Math.min(b0, lb[1]) : b0;
            const lastT = payload.period.end;
            const live = isLive(deps.range()) && b >= lastT - payload.interval_seconds * 1500;
            deps.onRange(
              live
                ? { kind: 'last', seconds: readableSeconds((Date.now() - a) / 1000) }
                : { kind: 'abs', start: Math.round(a), end: Math.round(b) },
            );
          },
        });
        // the "part of anomaly events" line scans the whole project: it follows the chart
        const shown = report;
        const { start: pStart, end: pEnd } = payload.period;
        fetchReportEvents(name, windowText(wide))
          .then((events) => {
            if (gen !== chartGen || report !== shown || !shown) return;
            shown.setEvents(events.filter((e) => e.end >= pStart && e.start <= pEnd));
          })
          .catch(() => undefined);
        const cap = document.createElement('p');
        cap.className = 'dtk-mp-cap';
        cap.textContent =
          'Ctrl (⌘) + scroll to zoom, drag to pan, double-click for everything loaded. The range above follows the chart; ' +
          'history three times the range is loaded, so zooming out is instant.';
        host.appendChild(cap);
      }
      paintTiles();
    } catch (e) {
      if (gen !== chartGen) return;
      host.classList.remove('dtk-mp-reloading');
      report?.destroy();
      report = null;
      host.innerHTML = `<div class="dtk-ui-banner">Could not load the chart: ${esc((e as Error).message)}</div>`;
    }
  }

  function chartTab(): void {
    tilesEl = document.createElement('div');
    tilesEl.className = 'dtk-mp-tiles';
    const fig = document.createElement('div');
    fig.className = 'dtk-mp-chart';
    const cards = document.createElement('div');
    cards.className = 'dtk-mp-cards';
    const related = document.createElement('section');
    related.className = 'dtk-mp-card';
    related.innerHTML = '<h2 class="dtk-mp-h2">Related metrics</h2><div class="dtk-inc-muted">Loading…</div>';
    const watched = document.createElement('section');
    watched.className = 'dtk-mp-card';
    watched.innerHTML = `<h2 class="dtk-mp-h2">How it is watched</h2>${watchHtml(deps.boot()?.watch)}`;
    cards.append(watched, related);
    panel.append(tilesEl, fig, cards);
    paintTiles();
    void loadChart(fig);
    void fetchRelated(name)
      .then((r) => {
        const html = relatedHtml(r);
        related.innerHTML =
          '<h2 class="dtk-mp-h2">Related metrics</h2>' +
          (html || '<p class="dtk-inc-muted">No declared family, shared table or learned link.</p>');
        related.onclick = (e): void => {
          const chip = (e.target as HTMLElement).closest<HTMLElement>('[data-metric]');
          if (chip) deps.onOpenMetric(chip.dataset.metric as string);
        };
      })
      .catch(() => {
        related.innerHTML = '<h2 class="dtk-mp-h2">Related metrics</h2><p class="dtk-inc-muted">Unavailable.</p>';
      });
    const row = deps.row();
    if (deps.onCleanPreview && deps.onCleanExecute && row && (row.stale_detectors ?? 0) > 0) {
      const clean = document.createElement('section');
      clean.className = 'dtk-mp-card dtk-mp-clean';
      clean.innerHTML =
        `<h2 class="dtk-mp-h2">Old detector results</h2><p>${row.stale_detectors} superseded detector ` +
        `generation(s) are still stored. They are not drawn, but they take space.</p>`;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'dtk-ui-actionbtn';
      btn.textContent = 'Clean stale…';
      btn.onclick = async (): Promise<void> => {
        btn.disabled = true;
        const preview = await deps.onCleanPreview?.(name);
        if (!preview) {
          btn.disabled = false;
          return;
        }
        if (!window.confirm(`Delete the stored rows of ${row.stale_detectors} old detector generation(s) for ${name}?`)) {
          btn.disabled = false;
          return;
        }
        btn.textContent = 'Cleaning…';
        const ok = await deps.onCleanExecute?.(name);
        btn.textContent = ok ? 'Cleaned' : 'Clean failed';
        if (ok) {
          loaded = null;
          void loadChart(fig);
        }
      };
      clean.appendChild(btn);
      cards.appendChild(clean);
    }
    teardown = (): void => {
      chartGen++;
      report?.destroy();
      report = null;
      tilesEl = null;
    };
  }

  // ---- Tune -------------------------------------------------------------------
  function tuneTab(): void {
    const host = document.createElement('div');
    host.className = 'dtk-mp-tune';
    host.innerHTML = '<div class="dtk-inc-muted dtk-mp-loading">Loading the tuner…</div>';
    panel.appendChild(host);
    let handle: { destroy(): void } | null = null;
    let gone = false;
    void fetchTunePayload(name, deps.platformTuneUrl)
      .then((payload) => {
        if (gone) return;
        host.innerHTML = '';
        handle = renderTune(payload, host, { embedded: true, onApplied: () => deps.onApplied() });
      })
      .catch((e: Error) => {
        if (gone) return;
        host.innerHTML = `<div class="dtk-ui-banner">${esc(e.message)}</div>`;
      });
    teardown = (): void => {
      gone = true;
      handle?.destroy();
    };
  }

  // ---- Settings ---------------------------------------------------------------
  function settingsTab(): void {
    const watched = document.createElement('section');
    watched.className = 'dtk-mp-card';
    watched.innerHTML = `<h2 class="dtk-mp-h2">How it is watched, in words</h2>${watchHtml(deps.boot()?.watch)}`;
    const host = document.createElement('div');
    host.className = 'dtk-mp-settings';
    panel.append(watched, host);
    let gone = false;
    if (deps.mountEditor) {
      void deps.mountEditor(host, name).then((h) => {
        if (gone) h?.close();
        else editor = h;
      });
    } else {
      host.innerHTML = '<div class="dtk-inc-muted">Loading the config…</div>';
      void fetchMetricText(name)
        .then((src) => {
          if (gone) return;
          host.replaceChildren(readOnlySettings(src, deps.formMeta));
        })
        .catch((e: Error) => {
          if (!gone) host.innerHTML = `<div class="dtk-ui-banner">${esc(e.message)}</div>`;
        });
    }
    teardown = (): void => {
      gone = true;
      editor?.close();
      editor = null;
    };
  }

  // ---- Incidents --------------------------------------------------------------
  function incidentsTab(): void {
    const host = document.createElement('div');
    panel.appendChild(host);
    const st = newIncidentsState();
    st.loading = true;
    st.showBlips = true;
    const paint = (): void => {
      host.replaceChildren(
        buildIncidentsView(
          st,
          {
            onOpenMetric: (n) => {
              if (n !== name) deps.onOpenMetric(n);
            },
            onOpenIncident: (id) => deps.onOpenIncident(id),
            onToggleBlips: () => {
              st.showBlips = !st.showBlips;
              void load();
            },
            loadDetail: async () => null,
            repaint: paint,
          },
          Date.now(),
        ),
      );
    };
    let gone = false;
    const load = async (): Promise<void> => {
      st.loading = true;
      paint();
      try {
        const w = windowText(deps.range());
        const [events, groups] = await Promise.all([
          fetchEvents(w, { multiMetric: false, includeUnalerted: st.showBlips }),
          fetchAlertGroups(w, false).catch(() => null),
        ]);
        if (gone) return;
        const mine = events.events.filter((e) => e.members.some((m) => m.metric === name));
        st.events = { ...events, events: mine, unalerted_hidden: 0 };
        st.groups = groups;
      } catch (e) {
        st.error = (e as Error).message;
      } finally {
        st.loading = false;
        if (!gone) paint();
      }
    };
    void load();
    teardown = (): void => {
      gone = true;
    };
  }

  // ---- History ----------------------------------------------------------------
  function historyTab(): void {
    const host = document.createElement('div');
    host.className = 'dtk-mp-history';
    host.innerHTML = '<div class="dtk-inc-muted">Loading the history…</div>';
    panel.appendChild(host);
    let gone = false;
    const viewer = document.createElement('div');
    void fetchHistory(name)
      .then((h: MetricHistoryResponse) => {
        if (gone) return;
        const when = (iso: string | null): string => (iso ? fmtStamp(Date.parse(iso)).slice(0, 16) : '—');
        const files = (title: string, lead: string, list: MetricHistoryResponse['versions']): string =>
          `<section class="dtk-mp-card"><h2 class="dtk-mp-h2">${esc(title)}</h2><p class="dtk-inc-muted">${lead}</p>` +
          (list.length
            ? `<table class="dtk-ui-table dtk-mp-htable"><thead><tr><th>When (UTC)</th><th>File</th><th></th></tr></thead><tbody>` +
              list
                .map(
                  (f) =>
                    `<tr><td class="mono">${esc(when(f.modified_at))}</td><td class="mono">${esc(f.name)}` +
                    `${f.kind === 'deleted' ? ' <span class="dtk-inc-muted">(deleted)</span>' : ''}</td>` +
                    `<td><button type="button" class="dtk-ui-linkbtn" data-file="${esc(f.file)}">View</button></td></tr>`,
                )
                .join('') +
              `</tbody></table>`
            : '<p class="dtk-inc-muted">None yet.</p>') +
          `</section>`;
        const runs = h.autotune.length
          ? `<table class="dtk-ui-table dtk-mp-htable"><thead><tr><th>When (UTC)</th><th>Status</th><th>Picked</th><th>Score</th></tr></thead><tbody>` +
            h.autotune
              .map(
                (r) =>
                  `<tr><td class="mono">${esc(when(r.created_at))}</td><td>${esc(r.status ?? '—')}${r.error_message ? ` <span class="dtk-inc-muted" title="${esc(r.error_message)}">(error)</span>` : ''}</td>` +
                  `<td class="mono">${esc(r.chosen_detector_type ?? '—')}</td>` +
                  `<td class="mono">${r.score != null ? esc(`${r.scoring_metric ?? 'score'} ${r.score.toFixed(3)}`) : '—'}</td></tr>`,
              )
              .join('') +
            `</tbody></table>`
          : '<p class="dtk-inc-muted">No autotune runs recorded.</p>';
        host.innerHTML =
          `<p class="dtk-mp-lastrun">Last pipeline run: <b class="mono">${esc(when(h.last_run))}</b>` +
          `${h.last_run ? ` <span class="dtk-inc-muted">(${esc(fmtAgo(Date.now(), Date.parse(h.last_run)))})</span>` : ''}</p>` +
          files(
            'Config versions',
            'Every save, tune Apply and delete archives the file it replaced under <span class="mono">metrics/.history/</span>.',
            h.versions,
          ) +
          files('Incident labels', 'The labels saved from the Tune tab; autotune learns from the newest.', h.labels) +
          `<section class="dtk-mp-card"><h2 class="dtk-mp-h2">Autotune runs</h2>${runs}</section>`;
        host.appendChild(viewer);
        host.onclick = async (e): Promise<void> => {
          const b = (e.target as HTMLElement).closest<HTMLElement>('[data-file]');
          if (!b) return;
          viewer.innerHTML = '<div class="dtk-inc-muted">Loading…</div>';
          try {
            const f = await fetchHistoryFile(name, b.dataset.file as string);
            viewer.innerHTML = `<section class="dtk-mp-card"><h2 class="dtk-mp-h2 mono">${esc(f.file)}</h2><pre class="dtk-mp-yaml">${esc(f.text)}</pre></section>`;
            viewer.scrollIntoView({ behavior: 'smooth', block: 'start' });
          } catch (err) {
            viewer.innerHTML = `<div class="dtk-ui-banner">${esc((err as Error).message)}</div>`;
          }
        };
      })
      .catch((e: Error) => {
        if (!gone) host.innerHTML = `<div class="dtk-ui-banner">${esc(e.message)}</div>`;
      });
    teardown = (): void => {
      gone = true;
    };
  }

  // ---- tab switching ----------------------------------------------------------
  function mountTab(): void {
    teardown?.();
    teardown = null;
    panel.innerHTML = '';
    tabs.querySelectorAll<HTMLElement>('[data-tab]').forEach((b) => {
      const on = b.dataset.tab === tab;
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', String(on));
    });
    if (tab === 'chart') chartTab();
    else if (tab === 'tune') tuneTab();
    else if (tab === 'settings') settingsTab();
    else if (tab === 'incidents') incidentsTab();
    else historyTab();
  }

  function setTab(t: MetricTab): void {
    if (tab === 'settings' && editor && !editor.requestClose()) return;
    editor = null;
    tab = t;
    deps.onTab(t);
    mountTab();
  }

  paintHead();
  mountTab();

  return {
    head,
    el,
    name,
    tab: () => tab,
    setTab: (t) => {
      if (t !== tab) setTab(t);
    },
    setRow: (): void => {
      paintHead();
      paintTiles();
    },
    setRange: (r: TimeRange): void => {
      if (tab === 'incidents') {
        mountTab();
        return;
      }
      if (tab !== 'chart') return;
      if (report && fits(r)) {
        const v = viewOf(r);
        if (v) report.setView(v[0], v[1]);
        else report.setView(-Infinity, Infinity);
      } else {
        const fig = panel.querySelector<HTMLElement>('.dtk-mp-chart');
        if (fig) void loadChart(fig);
      }
    },
    reload: (): void => {
      editor = null;
      mountTab();
    },
    leave: (force = false): boolean => {
      if (!force && editor && !editor.requestClose()) return false;
      editor = null;
      teardown?.();
      teardown = null;
      return true;
    },
  };
}

/**
 * A viewer's Settings: the Builder form, every control locked, with the YAML a click
 * away. A file that no longer parses has no form, so it opens on the YAML.
 */
function readOnlySettings(
  src: { text: string; file: string; data: Record<string, unknown> | null; sql?: string | null },
  meta: FormMeta | undefined,
): HTMLElement {
  const wrap = document.createElement('div');
  wrap.className = 'dtk-mp-ro';
  const bar = document.createElement('div');
  bar.className = 'dtk-mp-ro-bar';
  const note = document.createElement('p');
  note.className = 'dtk-inc-muted';
  note.innerHTML =
    `Read-only here: <span class="mono">${esc(src.file)}</span>. ` + 'Changes go through the config repository.';
  const switcher = document.createElement('div');
  switcher.className = 'dtk-mp-ro-switch';
  const body = document.createElement('div');
  body.className = 'dtk-mp-ro-body';
  const views: Array<[string, () => HTMLElement]> = [];
  if (src.data) {
    const data = src.data;
    const known = meta ?? { channels: [], profiles: [], default_profile: null };
    views.push(['Form', () => buildReadOnlyMetricForm(data, known, src.sql ?? null)]);
  }
  views.push([
    'YAML',
    () => {
      const pre = document.createElement('pre');
      pre.className = 'dtk-mp-yaml';
      pre.textContent = src.text;
      return pre;
    },
  ]);
  const buttons = views.map(([label, build]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'dtk-mp-ro-btn';
    b.textContent = label;
    b.onclick = (): void => {
      for (const other of buttons) other.classList.toggle('on', other === b);
      body.replaceChildren(build());
    };
    return b;
  });
  switcher.append(...buttons);
  bar.append(note, switcher);
  wrap.append(bar, body);
  buttons[0]?.click();
  return wrap;
}

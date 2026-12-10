// The Events view: what broke, grouped across metrics (RFC 0002).
//
// One row per event, newest first: when, the headline metric, the members that
// broke with it BY STRUCTURE (a total and its slices, metrics on one source
// table), and the metrics that were merely anomalous at the same time (listed,
// never merged). Clicking a row expands its detail (fetched on demand): each
// member's streak, deviation from the band and share of the total, the edges
// that joined them, and links to the neighbours' own events. Clicking a metric
// opens its usual detail overlay. Read-only on both doors.

import { esc, fmtDuration, fmtStamp } from './format';
import type { EventDetail, EventSummary, EventsListResponse } from './payload';

export interface EventsCallbacks {
  onOpenMetric(name: string): void;
  onToggle(key: 'multiMetric' | 'includeUnalerted'): void;
  /** Load one event's detail; resolves null after a failure the caller already toasted. */
  loadDetail(id: string): Promise<EventDetail | null>;
  /** The view was rebuilt while a detail loaded: repaint so it shows. */
  repaint(): void;
}

export interface EventsViewState {
  data: EventsListResponse | null;
  loading: boolean;
  error: string | null;
  multiMetric: boolean;
  includeUnalerted: boolean;
  expanded: Set<string>;
  details: Map<string, EventDetail>;
}

const ROLE_LABEL: Record<string, string> = {
  headline: 'headline',
  total: 'total',
  parent: 'parent slice',
  slice: 'slice',
  sibling: 'sibling slice',
  ratio: 'ratio',
  part: 'part',
  same_source: 'same source',
  lineage: 'family',
  co_anomaly: 'breaks with it (learned)',
};

const ms = (iso: string): number => Date.parse(iso);

function span(startIso: string, endIso: string): string {
  const a = ms(startIso);
  const b = ms(endIso);
  const day = fmtStamp(a).slice(0, 10);
  const t = (x: number): string => fmtStamp(x).slice(11, 16);
  const end = fmtStamp(b).slice(0, 10) === day ? t(b) : fmtStamp(b).slice(0, 16);
  return `${day} ${t(a)} → ${end}`;
}

function pct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  const p = v * 100;
  return `${p > 0 ? '+' : ''}${Math.abs(p) >= 10 ? p.toFixed(0) : p.toFixed(1)}%`;
}

function memberChip(m: { metric: string; role: string; kind: string; alerted: boolean }): string {
  const cls = ['dtk-ev-chip', `role-${m.role}`, m.kind === 'no_data' ? 'nodata' : ''].join(' ');
  const bell = m.alerted ? '<span class="dtk-ev-bell" title="alerted">●</span>' : '';
  const role = m.role === 'headline' ? '' : `<span class="dtk-ev-role">${esc(ROLE_LABEL[m.role] ?? m.role)}</span>`;
  const kind = m.kind === 'no_data' ? '<span class="dtk-ev-role">no data</span>' : '';
  return (
    `<button type="button" class="${cls}" data-metric="${esc(m.metric)}">` +
    `${bell}<span>${esc(m.metric)}</span>${role}${kind}</button>`
  );
}

function detailHtml(d: EventDetail): string {
  const rows = d.members
    .map((m) => {
      const share =
        m.share_of_headline_deviation !== undefined && m.share_of_headline_deviation !== null
          ? `${Math.round(m.share_of_headline_deviation * 100)}% of the total's move`
          : '';
      const dir = m.direction === 'down' ? '↓' : m.direction === 'up' ? '↑' : m.direction === 'mixed' ? '↕' : '';
      return (
        `<tr><td><button type="button" class="dtk-ev-link" data-metric="${esc(m.metric)}">${esc(m.metric)}</button></td>` +
        `<td>${esc(ROLE_LABEL[m.role] ?? m.role)}</td>` +
        `<td>${m.kind === 'no_data' ? 'no data' : 'anomaly'}</td>` +
        `<td class="mono">${esc(span(m.start, m.end))}</td>` +
        `<td class="mono">${m.points}</td>` +
        `<td class="mono">${dir} ${esc(pct(m.deviation))}</td>` +
        `<td>${esc(share)}</td>` +
        `<td>${m.alerted ? 'alerted' : '—'}${m.open ? ' · open' : ''}</td></tr>`
      );
    })
    .join('');
  const edges = d.edges.length
    ? d.edges
        .map((e) => {
          const why =
            e.reason === 'lineage'
              ? `one family${e.measure ? ` (measure ${esc(e.measure)})` : ''}`
              : e.reason === 'same_source'
                ? `same source table${e.tables && e.tables.length ? ` ${esc(e.tables.join(', '))}` : ''}`
                : e.reason === 'co_anomaly'
                  ? `learned link: ${esc(e.to ?? e.b)} broke with ${esc(e.from ?? e.a)} in ${
                      e.share != null ? Math.round(e.share * 100) + '% of its episodes' : 'its episodes'
                    }${e.lift != null ? `, ${e.lift.toFixed(1)}× chance` : ''}`
                  : esc(e.reason);
          return `<li><b>${esc(e.a)}</b> ↔ <b>${esc(e.b)}</b>: ${why}</li>`;
        })
        .join('')
    : '<li>a single metric</li>';
  const seen = new Set<string>();
  const neighbours = d.also_anomalous
    .filter((n) => (seen.has(n.metric) ? false : (seen.add(n.metric), true)))
    .map(
      (n) =>
        `<li><button type="button" class="dtk-ev-link" data-metric="${esc(n.metric)}">${esc(n.metric)}</button>` +
        ` <span class="dtk-ev-muted">${n.kind === 'no_data' ? 'no data' : 'anomaly'}, ${esc(span(n.start, n.end))}</span>` +
        (n.event ? ` <button type="button" class="dtk-ev-jump" data-event="${esc(n.event)}">its event →</button>` : '') +
        `</li>`,
    )
    .join('');
  return (
    `<table class="dtk-ev-detail"><thead><tr><th>metric</th><th>role</th><th>kind</th><th>when</th>` +
    `<th>points</th><th>deviation</th><th>share</th><th>alert</th></tr></thead><tbody>${rows}</tbody></table>` +
    `<div class="dtk-ev-cols"><div><div class="dtk-ev-h">Why they're one event</div><ul>${edges}</ul></div>` +
    (neighbours
      ? `<div><div class="dtk-ev-h">Also anomalous at the same time <span class="dtk-ev-muted">(no structural link, not merged)</span></div><ul>${neighbours}</ul></div>`
      : '') +
    `</div>`
  );
}

/** Build the Events view into a fresh element. */
export function buildEventsView(st: EventsViewState, cb: EventsCallbacks): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ev';

  const bar = document.createElement('div');
  bar.className = 'dtk-ev-bar';
  const count = st.data
    ? `${st.data.events_total} event${st.data.events_total === 1 ? '' : 's'} across ${st.data.metrics_scanned} metric${st.data.metrics_scanned === 1 ? '' : 's'}`
    : st.loading
      ? 'Loading events…'
      : '';
  bar.innerHTML =
    `<span class="dtk-ev-count">${esc(count)}</span>` +
    `<span class="dtk-ev-toggles">` +
    `<button type="button" class="dtk-ui-tag${st.multiMetric ? ' on' : ''}" data-toggle="multiMetric">several metrics only</button>` +
    `<button type="button" class="dtk-ui-tag${st.includeUnalerted ? ' on' : ''}" data-toggle="includeUnalerted">include unalerted</button>` +
    `</span>`;
  bar.querySelectorAll<HTMLButtonElement>('[data-toggle]').forEach((b) => {
    b.onclick = (): void => cb.onToggle(b.dataset.toggle as 'multiMetric' | 'includeUnalerted');
  });
  root.appendChild(bar);

  if (st.error) {
    const err = document.createElement('div');
    err.className = 'dtk-ui-banner';
    err.textContent = `Failed to load events: ${st.error}`;
    root.appendChild(err);
    return root;
  }
  const events: EventSummary[] = st.data?.events ?? [];
  if (!st.loading && st.data && events.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'dtk-ui-empty';
    empty.textContent = st.includeUnalerted
      ? 'No anomalies in this window.'
      : 'No alerted events in this window. Include unalerted to see the smaller blips.';
    root.appendChild(empty);
    return root;
  }

  const list = document.createElement('div');
  list.className = 'dtk-ui-table-wrap dtk-ev-list';
  for (const ev of events) {
    const row = document.createElement('div');
    row.className = 'dtk-ev-row' + (st.expanded.has(ev.id) ? ' open' : '');
    row.id = `dtk-ev-${ev.id}`;
    const head = document.createElement('div');
    head.className = 'dtk-ev-head';
    const dur = fmtDuration(ms(ev.start), ms(ev.end) + 1);
    const others = ev.members.filter((m) => m.metric !== ev.headline || m.role !== 'headline');
    const headMember = ev.members.find((m) => m.role === 'headline') ?? ev.members[0];
    head.innerHTML =
      `<span class="dtk-ev-dot${ev.open ? ' live' : ''}${ev.alerted ? ' alerted' : ''}" title="${ev.open ? 'still going' : 'over'}"></span>` +
      `<span class="dtk-ev-when mono">${esc(span(ev.start, ev.end))} <span class="dtk-ev-muted">(${esc(dur)})</span></span>` +
      `<span class="dtk-ev-members">${headMember ? memberChip(headMember) : ''}${others.map(memberChip).join('')}</span>` +
      (ev.also_anomalous.length
        ? `<span class="dtk-ev-also" title="anomalous at the same time, no structural link">+ ${ev.also_anomalous.length} also anomalous</span>`
        : '') +
      (ev.alert_groups && ev.alert_groups.length
        ? `<span class="dtk-ev-group" title="delivered as one grouped alert (alert group ${esc(ev.alert_groups.join(', '))})">✉ ${
            ev.alert_groups.length === 1 ? 'one alert group' : `${ev.alert_groups.length} alert groups`
          }</span>`
        : '');
    row.appendChild(head);
    const body = document.createElement('div');
    body.className = 'dtk-ev-body';
    const detail = st.details.get(ev.id);
    if (st.expanded.has(ev.id)) body.innerHTML = detail ? detailHtml(detail) : '<div class="dtk-ev-muted">Loading…</div>';
    row.appendChild(body);

    head.onclick = (e): void => {
      const target = e.target as HTMLElement;
      const chip = target.closest<HTMLElement>('[data-metric]');
      if (chip) {
        cb.onOpenMetric(chip.dataset.metric as string);
        return;
      }
      void toggle(ev.id, row, body);
    };
    body.onclick = (e): void => {
      const target = e.target as HTMLElement;
      const link = target.closest<HTMLElement>('[data-metric]');
      if (link) {
        cb.onOpenMetric(link.dataset.metric as string);
        return;
      }
      const jump = target.closest<HTMLElement>('[data-event]');
      if (jump) {
        const id = jump.dataset.event as string;
        const other = root.querySelector<HTMLElement>(`#dtk-ev-${CSS.escape(id)}`);
        if (other) {
          other.scrollIntoView({ behavior: 'smooth', block: 'center' });
          if (!st.expanded.has(id)) other.querySelector<HTMLElement>('.dtk-ev-head')?.click();
        }
      }
    };
    list.appendChild(row);
  }
  root.appendChild(list);

  async function toggle(id: string, row: HTMLElement, body: HTMLElement): Promise<void> {
    if (st.expanded.has(id)) {
      st.expanded.delete(id);
      row.classList.remove('open');
      body.innerHTML = '';
      return;
    }
    st.expanded.add(id);
    row.classList.add('open');
    const cached = st.details.get(id);
    if (cached) {
      body.innerHTML = detailHtml(cached);
      return;
    }
    body.innerHTML = '<div class="dtk-ev-muted">Loading…</div>';
    const d = await cb.loadDetail(id);
    if (!st.expanded.has(id)) return;
    if (d) st.details.set(id, d);
    if (!body.isConnected) {
      cb.repaint(); // the view was rebuilt meanwhile (a stats row landed)
      return;
    }
    if (d) {
      body.innerHTML = detailHtml(d);
    } else {
      body.innerHTML = '<div class="dtk-ev-muted">Could not load this event (the window may have moved — refresh).</div>';
    }
  }

  return root;
}

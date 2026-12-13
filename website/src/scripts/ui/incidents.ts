// Incidents (RFC 0004 phase 2): what broke, which metrics broke together, and
// what was sent about it.
//
// One table grouped by day, newest first, over the anomaly events (RFC 0002,
// `GET …/events`) joined with the alert groups that delivered them
// (`GET …/alert-groups`). The columns answer one question each: is it still
// going, what broke (a title plus each member with its deviation), when it
// started, how long it lasted, and what was sent. Blips that sent no alert hide
// behind one checkbox that shows their count. A row opens in place into three
// numbered sections: how far each metric moved, what happened in order, and what
// was unusual at the same time without being part of it. "Incident" is only the
// UI word: the API and MCP keep "event" and "alert group". Read-only.

import { esc, fmtDuration, fmtStamp } from './format';
import type { AlertGroup, AlertGroupsResponse, EventDetail, EventMember, EventSummary, EventsListResponse } from './payload';

export interface IncidentsCallbacks {
  onOpenMetric(name: string): void;
  /** Open the incident page (RFC 0004); without it a row opens in place, as before. */
  onOpenIncident?(id: string): void;
  onToggleBlips(): void;
  /** Load one incident's detail; resolves null after a failure the caller already toasted. */
  loadDetail(id: string): Promise<EventDetail | null>;
  /** The view was rebuilt while a detail loaded: repaint so it shows. */
  repaint(): void;
}

export interface IncidentsViewState {
  events: EventsListResponse | null;
  groups: AlertGroupsResponse | null;
  loading: boolean;
  error: string | null;
  showBlips: boolean;
  expanded: Set<string>;
  details: Map<string, EventDetail>;
}

export function newIncidentsState(): IncidentsViewState {
  return {
    events: null,
    groups: null,
    loading: false,
    error: null,
    showBlips: false,
    expanded: new Set(),
    details: new Map(),
  };
}

/** How a member relates to the incident's headline, in words. */
export const ROLE_LABEL: Record<string, string> = {
  headline: 'broke first',
  total: 'the total',
  parent: 'a coarser slice',
  slice: 'a slice',
  sibling: 'another slice',
  ratio: 'a ratio on it',
  part: 'a part of it',
  same_source: 'reads the same table',
  lineage: 'same family',
  co_anomaly: 'breaks with it (learned)',
};

const ms = (iso: string): number => Date.parse(iso);
const hm = (iso: string): string => fmtStamp(ms(iso)).slice(11, 16);
const stamp = (iso: string | null): string => (iso ? fmtStamp(ms(iso)).slice(0, 16) : '—');
const plural = (n: number, one: string, many = one + 's'): string => `${n} ${n === 1 ? one : many}`;

export function pctDev(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '';
  const p = v * 100;
  const r = Math.abs(p) >= 10 ? p.toFixed(0) : p.toFixed(1);
  return `${p > 0 ? '+' : p < 0 ? '−' : ''}${r.replace('-', '')}%`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

/** "Today · 11 Dec" / "Yesterday · 10 Dec" / "Mon · 8 Dec" (UTC, like every stamp here). */
export function dayLabel(dayIso: string, nowMs: number): string {
  const d = new Date(`${dayIso}T00:00:00Z`);
  const today = new Date(nowMs).toISOString().slice(0, 10);
  const yesterday = new Date(nowMs - 86_400_000).toISOString().slice(0, 10);
  const date = `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
  const lead = dayIso === today ? 'Today' : dayIso === yesterday ? 'Yesterday' : DAYS[d.getUTCDay()];
  const year = d.getUTCFullYear() === new Date(nowMs).getUTCFullYear() ? '' : ` ${d.getUTCFullYear()}`;
  return `${lead} · ${date}${year}`;
}

/** What was sent about an incident, in a few words, plus the groups it went out as. */
export function sentSummary(ev: EventSummary, groups: AlertGroup[]): string {
  const mine = groups.filter((g) => ev.alert_groups?.includes(g.group_id));
  if (mine.length) {
    return mine
      .map((g) => `one message to ${g.channel} for ${plural(g.member_count, 'metric')}`)
      .join('; ');
  }
  const alerted = new Set(ev.members.filter((m) => m.alerted).map((m) => m.metric));
  if (!alerted.size) return 'nothing';
  return alerted.size === 1 ? 'one alert' : `${alerted.size} alerts, one per metric`;
}

/** A short title: the headline metric, and how many broke with it. */
function titleHtml(ev: EventSummary): string {
  const others = ev.metric_count - 1;
  return (
    `<span class="dtk-inc-name">${esc(ev.headline)}</span>` +
    (others > 0 ? ` <span class="dtk-inc-muted">and ${plural(others, 'related metric')}</span>` : '')
  );
}

function memberChip(m: { metric: string; role: string; kind: string; alerted: boolean; deviation?: number | null }): string {
  const dev = m.kind === 'no_data' ? 'no data' : pctDev(m.deviation);
  const role = m.role === 'headline' ? '' : ROLE_LABEL[m.role] ?? m.role;
  return (
    `<button type="button" class="dtk-inc-member${m.kind === 'no_data' ? ' nodata' : ''}" data-metric="${esc(m.metric)}"` +
    ` title="${esc(role || 'broke first')}${m.alerted ? ' · alerted' : ''}">` +
    `<span class="mono">${esc(m.metric)}</span>` +
    (dev ? `<span class="dtk-inc-dev">${esc(dev)}</span>` : '') +
    `</button>`
  );
}

/** How long it lasted: to its newest point, "so far" while it is still going. */
export function lasted(ev: EventSummary): string {
  if (ev.end === ev.start) return ev.open ? 'one point so far' : 'one point';
  const d = esc(fmtDuration(ms(ev.start), ms(ev.end) + 1));
  return ev.open ? `${d} <span class="dtk-inc-muted">so far</span>` : d;
}

export function statusChip(ev: EventSummary): string {
  if (!ev.alerted) return '<span class="dtk-inc-st blip">No alert</span>';
  return ev.open
    ? '<span class="dtk-inc-st live">Still going</span>'
    : '<span class="dtk-inc-st over">Over</span>';
}

// ---- the open row: three numbered sections ---------------------------------

function sectionHtml(n: number, title: string, lead: string, body: string): string {
  return (
    `<section class="dtk-inc-sec"><div class="dtk-inc-sec-h"><span class="dtk-inc-num">${n}</span>${esc(title)}</div>` +
    `<div class="dtk-inc-lead">${lead}</div>${body}</section>`
  );
}

function memberLine(m: EventMember, headline: string): string {
  const dir = m.direction === 'down' ? 'fell' : m.direction === 'up' ? 'rose' : 'moved';
  const dev = m.kind === 'no_data' ? 'stopped reporting' : `${dir} ${pctDev(m.deviation) || ''}`.trim();
  const share =
    m.share_of_headline_deviation != null
      ? ` · ${Math.round(m.share_of_headline_deviation * 100)}% of ${esc(headline)}'s move`
      : '';
  const role = m.metric === headline ? 'broke first' : ROLE_LABEL[m.role] ?? m.role;
  return (
    `<tr><td><button type="button" class="dtk-ev-link mono" data-metric="${esc(m.metric)}">${esc(m.metric)}</button></td>` +
    `<td class="dtk-inc-muted">${esc(role)}</td>` +
    `<td class="dtk-inc-move">${esc(dev)}${share ? `<div class="dtk-inc-muted">${share.slice(3)}</div>` : ''}</td>` +
    `<td class="mono">${esc(hm(m.start))} → ${m.open ? 'now' : esc(hm(m.end))}</td>` +
    `<td>${m.alerted ? 'alerted' : '<span class="dtk-inc-muted">no alert</span>'}</td></tr>`
  );
}

export function edgeReason(e: EventDetail['edges'][number]): string {
  if (e.reason === 'lineage') return `one family${e.measure ? ` (measure ${esc(e.measure)})` : ''}`;
  if (e.reason === 'same_source') {
    return `they read the same table${e.tables && e.tables.length ? ` ${esc(e.tables.join(', '))}` : ''}`;
  }
  if (e.reason === 'co_anomaly') {
    const share = e.share != null ? `${Math.round(e.share * 100)}% of its episodes` : 'its episodes';
    return `they broke together before (${share}${e.lift != null ? `, ${e.lift.toFixed(1)}× chance` : ''})`;
  }
  return esc(e.reason);
}

export interface Step {
  at: number;
  what: string;
  why: string;
}

/** What happened, in order: one line per step, and a second line that says why. */
export function steps(d: EventDetail, groups: AlertGroup[]): Step[] {
  const out: Step[] = [];
  const reasonFor = new Map<string, string>();
  for (const e of d.edges) {
    const other = e.a === d.headline ? e.b : e.b === d.headline ? e.a : null;
    if (other && !reasonFor.has(other)) reasonFor.set(other, edgeReason(e));
  }
  for (const e of d.edges) {
    for (const m of [e.a, e.b]) if (!reasonFor.has(m)) reasonFor.set(m, edgeReason(e));
  }
  const first = d.members.reduce((a, b) => (ms(b.start) < ms(a.start) ? b : a), d.members[0]);
  for (const m of d.members) {
    const verb =
      m.kind === 'no_data'
        ? 'stopped reporting'
        : m.direction === 'down'
          ? 'fell below its expected range'
          : m.direction === 'up'
            ? 'rose above its expected range'
            : 'left its expected range';
    const joined = m === first ? '' : ', joined this incident';
    out.push({
      at: ms(m.start),
      what: `<b class="mono">${esc(m.metric)}</b> ${verb}${joined}`,
      why:
        m === first
          ? `${pctDev(m.deviation) || 'off'} from expected over ${plural(m.points, 'point')}`
          : reasonFor.get(m.metric) ?? 'related to the others',
    });
  }
  const mine = groups.filter((g) => d.alert_groups?.includes(g.group_id));
  for (const g of mine) {
    if (g.opened_at) {
      out.push({
        at: ms(g.opened_at),
        what: `one alert sent to <b>${esc(g.channel)}</b>`,
        why: `grouping folded ${plural(g.member_count, 'metric')} of family ${esc(g.family)} into one message, led by ${esc(g.lead_metric)}`,
      });
    }
    for (const m of g.members) {
      if (m.recovered && m.recovered_at) {
        out.push({ at: ms(m.recovered_at), what: `<b class="mono">${esc(m.metric)}</b> recovered`, why: 'back inside its expected range' });
      }
    }
  }
  if (!mine.length) {
    for (const m of d.members.filter((x) => x.alerted)) {
      out.push({
        at: ms(m.start),
        what: `an alert went out for <b class="mono">${esc(m.metric)}</b>`,
        why: 'its alert rule held (each metric alerts on its own: no grouping for this incident)',
      });
    }
  }
  if (d.open) {
    out.push({
      // the last step: after the newest point and after any message sent about it
      at: Math.max(ms(d.end), ...out.map((x) => x.at)) + 1,
      what: 'still out of range, no new message',
      why: 'no repeat while it stays open; a recovery is sent when it ends (if the rule asks for one)',
    });
  }
  return out.sort((a, b) => a.at - b.at);
}

export function incidentDetailHtml(d: EventDetail, groups: AlertGroup[]): string {
  const membersBody =
    `<table class="dtk-ev-detail"><thead><tr><th>metric</th><th>role</th><th>move</th><th>when</th><th>alert</th></tr></thead>` +
    `<tbody>${d.members.map((m) => memberLine(m, d.headline)).join('')}</tbody></table>`;
  const s1 = sectionHtml(
    1,
    'How far each metric moved',
    'The gap from each metric’s own expected value, so metrics on different scales compare. Open a metric for its values and band.',
    membersBody,
  );
  const log = steps(d, groups)
    .map(
      (s) =>
        `<li><span class="dtk-inc-at mono">${esc(fmtStamp(s.at).slice(5, 16))}</span>` +
        `<div><div>${s.what}</div><div class="dtk-inc-why">${s.why}</div></div></li>`,
    )
    .join('');
  const s2 = sectionHtml(2, 'What happened, in order', 'One line per step, and under it why.', `<ol class="dtk-inc-log">${log}</ol>`);
  const seen = new Set<string>();
  const near = d.also_anomalous
    .filter((n) => (seen.has(n.metric) ? false : (seen.add(n.metric), true)))
    .map(
      (n) =>
        `<li><button type="button" class="dtk-ev-link mono" data-metric="${esc(n.metric)}">${esc(n.metric)}</button>` +
        ` <span class="dtk-inc-muted">${n.kind === 'no_data' ? 'no data' : 'anomaly'}, ${esc(stamp(n.start))} → ${esc(hm(n.end))}.` +
        ` No declared family, shared table or learned link joins it to these metrics.</span>` +
        (n.event ? ` <button type="button" class="dtk-ev-jump" data-event="${esc(n.event)}">its incident →</button>` : '') +
        `</li>`,
    )
    .join('');
  const s3 = near
    ? sectionHtml(
        3,
        'Unusual at the same time, but not part of it',
        'These broke in the same window with nothing that connects them to this incident, so they stay separate.',
        `<ul class="dtk-inc-near">${near}</ul>`,
      )
    : '';
  return s1 + s2 + s3;
}

// ---- the list ----------------------------------------------------------------

/** Build the Incidents place body (the heading is the caller's). */
export function buildIncidentsView(st: IncidentsViewState, cb: IncidentsCallbacks, nowMs: number): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ev dtk-inc';
  const data = st.events;
  const groups = st.groups?.groups ?? [];

  const bar = document.createElement('div');
  bar.className = 'dtk-ev-bar';
  const events: EventSummary[] = data?.events ?? [];
  const alerted = events.filter((e) => e.alerted);
  const live = alerted.filter((e) => e.open).length;
  const blips = st.showBlips ? events.length - alerted.length : data?.unalerted_hidden ?? 0;
  // a reload keeps the last list on screen, dimmed, until the new one lands
  if (data && st.loading) root.classList.add('dtk-inc-refreshing');
  const count = data
    ? `${plural(alerted.length, 'incident')}${live ? ` · ${live} still going` : ''} · ${data.metrics_scanned} metrics watched` +
      (st.loading ? ' · refreshing…' : '')
    : st.loading
      ? 'Loading incidents…'
      : '';
  bar.innerHTML =
    `<span class="dtk-ev-count">${esc(count)}</span>` +
    (data && (blips > 0 || st.showBlips)
      ? `<label class="dtk-inc-check"><input type="checkbox"${st.showBlips ? ' checked' : ''}> ` +
        `Show ${plural(blips, 'blip')} that sent no alert</label>`
      : '');
  const check = bar.querySelector<HTMLInputElement>('input');
  if (check) check.onchange = (): void => cb.onToggleBlips();
  root.appendChild(bar);

  if (st.error) {
    const err = document.createElement('div');
    err.className = 'dtk-ui-banner';
    err.textContent = `Failed to load incidents: ${st.error}`;
    root.appendChild(err);
    return root;
  }
  if (!data) return root;
  if (!events.length) {
    const empty = document.createElement('div');
    empty.className = 'dtk-ui-empty';
    empty.innerHTML =
      'Nothing broke in this range.' +
      (blips ? ' <span class="dtk-inc-muted">Tick the box above to see the small blips no rule alerted on.</span>' : '');
    root.appendChild(empty);
    return root;
  }

  const wrap = document.createElement('div');
  wrap.className = 'dtk-ui-table-wrap';
  const table = document.createElement('table');
  table.className = 'dtk-ui-table dtk-inc-table';
  table.innerHTML =
    '<thead><tr><th>Status</th><th>What broke</th><th>Started</th><th>Lasted</th><th>Sent</th></tr></thead>';
  const body = document.createElement('tbody');
  let day = '';
  for (const ev of events) {
    const d = ev.start.slice(0, 10);
    if (d !== day) {
      day = d;
      const tr = document.createElement('tr');
      tr.className = 'dtk-inc-day';
      tr.innerHTML = `<td colspan="5">${esc(dayLabel(d, nowMs))}</td>`;
      body.appendChild(tr);
    }
    const open = st.expanded.has(ev.id);
    const tr = document.createElement('tr');
    tr.className = 'dtk-inc-row' + (open ? ' open' : '') + (ev.alerted ? '' : ' blip');
    tr.id = `dtk-inc-${ev.id}`;
    const head = ev.members.find((m) => m.role === 'headline') ?? ev.members[0];
    const others = ev.members.filter((m) => m !== head);
    tr.innerHTML =
      `<td>${statusChip(ev)}</td>` +
      `<td class="dtk-inc-what"><div class="dtk-inc-title"><span class="dtk-inc-chev">${cb.onOpenIncident ? '›' : open ? '▾' : '▸'}</span>${titleHtml(ev)}</div>` +
      `<div class="dtk-inc-members">${[head, ...others].filter(Boolean).map(memberChip).join('')}</div></td>` +
      `<td class="mono">${esc(hm(ev.start))}</td>` +
      `<td class="mono">${lasted(ev)}</td>` +
      `<td class="dtk-inc-sent">${esc(sentSummary(ev, groups))}</td>`;
    body.appendChild(tr);
    const detailRow = document.createElement('tr');
    detailRow.className = 'dtk-inc-detail';
    detailRow.hidden = !open;
    const cell = document.createElement('td');
    cell.colSpan = 5;
    const det = st.details.get(ev.id);
    if (open) cell.innerHTML = det ? incidentDetailHtml(det, groups) : '<div class="dtk-inc-muted">Loading…</div>';
    detailRow.appendChild(cell);
    body.appendChild(detailRow);

    tr.onclick = (e): void => {
      const chip = (e.target as HTMLElement).closest<HTMLElement>('[data-metric]');
      if (chip) {
        cb.onOpenMetric(chip.dataset.metric as string);
        return;
      }
      if (cb.onOpenIncident) {
        cb.onOpenIncident(ev.id);
        return;
      }
      void toggle(ev.id, tr, detailRow, cell);
    };
    cell.onclick = (e): void => {
      const target = e.target as HTMLElement;
      const link = target.closest<HTMLElement>('[data-metric]');
      if (link) {
        cb.onOpenMetric(link.dataset.metric as string);
        return;
      }
      const jump = target.closest<HTMLElement>('[data-event]');
      if (jump) {
        const other = root.querySelector<HTMLElement>(`#dtk-inc-${CSS.escape(jump.dataset.event as string)}`);
        if (other) {
          other.scrollIntoView({ behavior: 'smooth', block: 'center' });
          if (!st.expanded.has(jump.dataset.event as string)) other.click();
        }
      }
    };
  }
  table.appendChild(body);
  wrap.appendChild(table);
  root.appendChild(wrap);

  async function toggle(id: string, tr: HTMLElement, detailRow: HTMLTableRowElement, cell: HTMLElement): Promise<void> {
    const chev = tr.querySelector('.dtk-inc-chev');
    if (st.expanded.has(id)) {
      st.expanded.delete(id);
      tr.classList.remove('open');
      detailRow.hidden = true;
      cell.innerHTML = '';
      if (chev) chev.textContent = '▸';
      return;
    }
    st.expanded.add(id);
    tr.classList.add('open');
    detailRow.hidden = false;
    if (chev) chev.textContent = '▾';
    const cached = st.details.get(id);
    if (cached) {
      cell.innerHTML = incidentDetailHtml(cached, groups);
      return;
    }
    cell.innerHTML = '<div class="dtk-inc-muted">Loading…</div>';
    const d = await cb.loadDetail(id);
    if (!st.expanded.has(id)) return;
    if (d) st.details.set(id, d);
    if (!cell.isConnected) {
      cb.repaint();
      return;
    }
    cell.innerHTML = d
      ? incidentDetailHtml(d, groups)
      : '<div class="dtk-inc-muted">Could not load this incident (the range may have moved — refresh).</div>';
  }

  return root;
}

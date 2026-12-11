// Relations (RFC 0004 phase 2): which metrics belong together, and why that matters.
//
// One tab per kind of connection, each with its count, over `GET …/relations`:
//   Families      declared `lineage` — master–detail: the families on the left,
//                 the selected one as a tree (total → slices → ratios) on the right;
//   Same table    metrics whose SQL reads one table (automatic);
//   Broke together links `dtk correlate` learned from history;
//   Not connected metrics nothing joins to anything.
// Under the tabs one line says where the selected kind comes from and what it does in
// *this* project (Yes/No chips read from the config). "Look for undeclared slices" (the
// 30-day "looks derived" check) sits on the tab bar; a finding shows as a dashed row in
// the family it would join. Each metric carries its live status and opens its page.
// Read-only.

import { esc } from './format';
import type { HealthStatus, RelationsDerived, RelationsFamily, RelationsResponse } from './payload';

export type RelationsTab = 'families' | 'tables' | 'learned' | 'alone';
export const RELATIONS_TABS: readonly RelationsTab[] = ['families', 'tables', 'learned', 'alone'];

export interface RelationsCallbacks {
  onOpenMetric(name: string): void;
  /** Run the 30-day "looks derived" check (re-fetches with `derived=true`). */
  onCheckDerived(): void;
  onTab(tab: RelationsTab): void;
  onSelectFamily(measure: string): void;
  /** The metric's current status from the overview, or null while it loads. */
  statusOf(name: string): HealthStatus | null;
}

export interface RelationsViewState {
  data: RelationsResponse | null;
  loading: boolean;
  derivedLoading: boolean;
  error: string | null;
  tab: RelationsTab;
  family: string | null;
}

export function newRelationsState(tab: RelationsTab): RelationsViewState {
  return { data: null, loading: false, derivedLoading: false, error: null, tab, family: null };
}

const STATUS_WORD: Partial<Record<HealthStatus, string>> = {
  alerting: 'alerting',
  error: 'error',
  noisy: 'noisy',
  stale: 'stale',
  no_data: 'no data',
  disabled: 'disabled',
};

function sliceLabel(slice: Record<string, string>): string {
  const keys = Object.keys(slice).sort();
  return keys.length ? keys.map((k) => `${k} = ${slice[k]}`).join(', ') : 'total';
}

const pct = (v: number | null | undefined): string =>
  v === null || v === undefined || !Number.isFinite(v) ? '—' : `${Math.round(v * 100)}%`;

function metricLink(cb: RelationsCallbacks, metric: string): string {
  const st = cb.statusOf(metric);
  const word = st ? STATUS_WORD[st] : undefined;
  return (
    `<button type="button" class="dtk-rel-metric" data-metric="${esc(metric)}">` +
    `<span class="dtk-fam-dot${st ? ` st-${st}` : ''}" title="${esc(st ?? 'status loading')}"></span>` +
    `<span class="mono">${esc(metric)}</span>` +
    (word ? `<span class="dtk-rel-st st-${st}">${esc(word)}</span>` : '') +
    `</button>`
  );
}

function yesNo(label: string, on: boolean, title: string): string {
  return `<span class="dtk-rel-eff ${on ? 'yes' : 'no'}" title="${esc(title)}">${esc(label)}: <b>${on ? 'Yes' : 'No'}</b></span>`;
}

/** The tables worth showing: a table whose readers are all one family adds nothing. */
function sharedTables(d: RelationsResponse): { table: string; metrics: string[] }[] {
  const familyOf = new Map<string, string>();
  for (const f of d.families) for (const m of f.members) familyOf.set(m.metric, f.measure);
  return d.same_source.filter((g) => new Set(g.metrics.map((m) => familyOf.get(m) ?? `\u0000${m}`)).size > 1);
}

function familyMembers(f: RelationsFamily): Set<string> {
  const out = new Set<string>(f.members.map((m) => m.metric));
  if (f.total) out.add(f.total);
  for (const r of f.ratios) out.add(r.metric);
  return out;
}

/** Findings of the "looks derived" check, by the family the smaller metric would join. */
function findingsByFamily(d: RelationsResponse): { byFamily: Map<string, RelationsDerived[]>; loose: RelationsDerived[] } {
  const byFamily = new Map<string, RelationsDerived[]>();
  const loose: RelationsDerived[] = [];
  for (const p of d.looks_derived ?? []) {
    const fam = d.families.find((f) => familyMembers(f).has(p.larger) && !familyMembers(f).has(p.smaller));
    if (fam) {
      // one row per metric that would join: prefer the finding against the total
      const list = byFamily.get(fam.measure) ?? [];
      const at = list.findIndex((q) => q.smaller === p.smaller);
      if (at < 0) list.push(p);
      else if (p.larger === fam.total && list[at].larger !== fam.total) list[at] = p;
      byFamily.set(fam.measure, list);
    } else if (!d.families.some((f) => familyMembers(f).has(p.larger) && familyMembers(f).has(p.smaller))) {
      loose.push(p);
    }
  }
  return { byFamily, loose };
}

function notConnected(d: RelationsResponse): string[] {
  const linked = new Set<string>();
  for (const g of sharedTables(d)) for (const m of g.metrics) linked.add(m);
  for (const l of d.learned) {
    linked.add(l.metric);
    linked.add(l.linked_metric);
  }
  return d.unattached.filter((m) => !linked.has(m));
}

function findingRow(cb: RelationsCallbacks, p: RelationsDerived): string {
  const why =
    p.role === 'contained'
      ? `stays at or under it at ${pct(p.contained)} of points, about ${pct(p.share)} of it`
      : `moves with it (residual correlation ${p.residual_corr != null ? p.residual_corr.toFixed(2) : '—'})`;
  return (
    `<div class="dtk-rel-finding">${metricLink(cb, p.smaller)}` +
    `<span class="dtk-inc-muted">looks like a slice of</span>${metricLink(cb, p.larger)}` +
    `<div class="dtk-rel-why">Found, not declared: it ${esc(why)}. Declare <code>lineage</code> on ` +
    `<span class="mono">${esc(p.smaller)}</span> to add it, or list the pair in ` +
    `<code>correlation.independent</code> if they are not related.</div></div>`
  );
}

function familiesTab(d: RelationsResponse, st: RelationsViewState, cb: RelationsCallbacks): string {
  if (!d.families.length) {
    return (
      `<div class="dtk-ui-empty">No metric declares <code>lineage</code> yet. ` +
      `<span class="dtk-inc-muted">Look for undeclared slices above, or declare a measure and slice on two metrics.</span></div>`
    );
  }
  const { byFamily } = findingsByFamily(d);
  const selected = d.families.find((f) => f.measure === st.family) ?? d.families[0];
  const items = d.families
    .map((f) => {
      const members = [...familyMembers(f)];
      const alerting = members.filter((m) => cb.statusOf(m) === 'alerting').length;
      const slices = f.members.filter((m) => m.metric !== f.total).length;
      const found = byFamily.get(f.measure)?.length ?? 0;
      return (
        `<button type="button" class="dtk-rel-fam${f === selected ? ' on' : ''}" data-family="${esc(f.measure)}">` +
        `<span class="dtk-rel-fam-name mono">${esc(f.measure)}</span>` +
        `<span class="dtk-rel-fam-meta">${slices} slice${slices === 1 ? '' : 's'}` +
        `${f.ratios.length ? ` · ${f.ratios.length} ratio${f.ratios.length === 1 ? '' : 's'}` : ''}` +
        `${alerting ? ` · <span class="dtk-rel-st st-alerting">${alerting} alerting</span>` : ''}` +
        `${found ? ` · <span class="dtk-rel-found">${found} found, not declared</span>` : ''}</span></button>`
      );
    })
    .join('');
  const f = selected;
  const totalRow = f.total
    ? `<div class="dtk-rel-node lvl0">${metricLink(cb, f.total)}<span class="dtk-rel-slice">total</span></div>`
    : `<div class="dtk-rel-node lvl0 dtk-inc-muted">No total declared: the slices still join one incident.</div>`;
  const slices = f.members
    .filter((m) => m.metric !== f.total)
    .map((m) => {
      const depth = Math.min(3, Object.keys(m.slice).length);
      return `<div class="dtk-rel-node lvl${depth}">${metricLink(cb, m.metric)}<span class="dtk-rel-slice">${esc(sliceLabel(m.slice))}</span></div>`;
    })
    .join('');
  const ratios = f.ratios
    .map((r) => `<div class="dtk-rel-node lvl1">${metricLink(cb, r.metric)}<span class="dtk-rel-slice">ratio · ${esc(r.role)}</span></div>`)
    .join('');
  const findings = (byFamily.get(f.measure) ?? []).map((p) => findingRow(cb, p)).join('');
  return (
    `<div class="dtk-rel-md"><div class="dtk-rel-list">${items}</div>` +
    `<div class="dtk-rel-tree"><div class="dtk-rel-tree-h"><span class="mono">${esc(f.measure)}</span>` +
    `<span class="dtk-inc-muted">measure · from each member’s <code>lineage:</code></span></div>` +
    `${totalRow}${slices}${ratios}${findings}</div></div>`
  );
}

function tablesTab(d: RelationsResponse, cb: RelationsCallbacks): string {
  const tables = sharedTables(d);
  const ignored = d.shared_tables.length
    ? `<div class="dtk-rel-quiet">Ignored: tables most metrics read, so they say nothing — <span class="mono">${esc(d.shared_tables.join(', '))}</span>.</div>`
    : '';
  if (!tables.length) {
    return `<div class="dtk-ui-empty">No two metrics outside one family read the same table.</div>${ignored}`;
  }
  const rows = tables
    .map(
      (g) =>
        `<div class="dtk-rel-row"><span class="dtk-rel-key mono">${esc(g.table)}</span>` +
        `<span class="dtk-rel-metrics">${g.metrics.map((m) => metricLink(cb, m)).join('')}</span></div>`,
    )
    .join('');
  return `<div class="dtk-rel-rows">${rows}</div>${ignored}`;
}

function learnedTab(d: RelationsResponse, cb: RelationsCallbacks): string {
  if (!d.learned.length) {
    return (
      `<div class="dtk-ui-empty">No links learned yet. ` +
      `<span class="dtk-inc-muted">Run <code>dtk correlate</code> to learn which metrics break together.</span></div>`
    );
  }
  const rows = d.learned
    .slice()
    .sort((a, b) => (b.lift ?? 0) - (a.lift ?? 0))
    .map(
      (l) =>
        `<div class="dtk-rel-row dtk-rel-sentence">When ${metricLink(cb, l.metric)} breaks →` +
        ` ${metricLink(cb, l.linked_metric)} breaks too, in ${l.co_episodes} of ${l.episodes} incidents` +
        `${l.lift != null ? `, <b>${l.lift.toFixed(1)}×</b> chance` : ''}</div>`,
    )
    .join('');
  return `<div class="dtk-rel-rows">${rows}</div>`;
}

function aloneTab(d: RelationsResponse, cb: RelationsCallbacks): string {
  const alone = notConnected(d);
  const { loose } = findingsByFamily(d);
  const findings = loose.length
    ? `<div class="dtk-rel-sub">Could start a family</div>${loose.map((p) => findingRow(cb, p)).join('')}`
    : '';
  if (!alone.length) return `<div class="dtk-ui-empty">Every metric is connected to at least one other.</div>${findings}`;
  return (
    `<div class="dtk-rel-metrics wrap">${alone.map((m) => metricLink(cb, m)).join('')}</div>` +
    `<div class="dtk-rel-quiet">To connect one, declare <code>lineage:</code> with its measure and slice, ` +
    `or let <code>dtk correlate</code> learn what it breaks with.</div>${findings}`
  );
}

/** Build the Relations place body (the heading is the caller's). */
export function buildRelationsView(st: RelationsViewState, cb: RelationsCallbacks): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ev dtk-rel';
  if (st.error) {
    const err = document.createElement('div');
    err.className = 'dtk-ui-banner';
    err.textContent = `Failed to load relations: ${st.error}`;
    root.appendChild(err);
    return root;
  }
  const d = st.data;
  if (!d) {
    const wait = document.createElement('div');
    wait.className = 'dtk-ev-count';
    wait.textContent = st.loading ? 'Loading relations…' : '';
    root.appendChild(wait);
    return root;
  }

  const counts: Record<RelationsTab, number> = {
    families: d.families.length,
    tables: sharedTables(d).length,
    learned: d.learned.length,
    alone: notConnected(d).length,
  };
  const labels: Record<RelationsTab, string> = {
    families: 'Families',
    tables: 'Same table',
    learned: 'Broke together',
    alone: 'Not connected',
  };
  const derivedLabel = st.derivedLoading
    ? 'Checking 30 days…'
    : d.looks_derived === null
      ? 'Look for undeclared slices'
      : d.looks_derived.length
        ? `${new Set(d.looks_derived.map((p) => p.smaller)).size} found · check again`
        : 'None found · check again';
  const bar = document.createElement('div');
  bar.className = 'dtk-rel-tabs';
  bar.innerHTML =
    `<div class="dtk-rel-tablist" role="tablist">` +
    RELATIONS_TABS.map(
      (t) =>
        `<button type="button" role="tab" class="dtk-rel-tab${st.tab === t ? ' on' : ''}" data-tab="${t}" aria-selected="${st.tab === t}">` +
        `${labels[t]} <span class="dtk-rel-count">${counts[t]}</span></button>`,
    ).join('') +
    `</div><button type="button" class="dtk-ui-btn dtk-rel-check" data-derived="1"${st.derivedLoading ? ' disabled' : ''}` +
    ` title="Read the last 30 days of every metric and find pairs that move like a total and its slice">${esc(derivedLabel)}</button>`;
  root.appendChild(bar);

  const grouping = d.alert_grouping === true;
  const effects: Record<RelationsTab, string> = {
    families:
      `<span>From each metric’s <code>lineage:</code></span>` +
      yesNo('one incident', true, 'their anomalies at the same time join one incident') +
      yesNo('one alert message', grouping, grouping ? 'correlation.alert_grouping is on' : 'set correlation.alert_grouping to fold them into one message') +
      yesNo('shown as related', true, 'listed on each metric’s page'),
    tables:
      `<span>Found in the SQL, automatically</span>` +
      yesNo('one incident', true, 'their anomalies at the same time join one incident') +
      yesNo('one alert message', false, 'only a declared family folds alerts') +
      yesNo('shown as related', true, 'listed on each metric’s page'),
    learned:
      `<span>Learned by <code>dtk correlate</code></span>` +
      yesNo('one incident', d.learned_links_used, d.learned_links_used ? 'correlation.learned_links is on' : 'set correlation.learned_links: true to join incidents by them') +
      yesNo('one alert message', false, 'only a declared family folds alerts') +
      yesNo('shown as related', true, 'listed on each metric’s page'),
    alone: `<span>Nothing joins these to another metric: each alerts on its own, and an incident holds only it.</span>`,
  };
  const line = document.createElement('div');
  line.className = 'dtk-rel-effects';
  line.innerHTML = effects[st.tab];
  root.appendChild(line);

  const body = document.createElement('div');
  body.className = 'dtk-rel-body';
  body.innerHTML =
    st.tab === 'families'
      ? familiesTab(d, st, cb)
      : st.tab === 'tables'
        ? tablesTab(d, cb)
        : st.tab === 'learned'
          ? learnedTab(d, cb)
          : aloneTab(d, cb);
  root.appendChild(body);

  root.onclick = (e): void => {
    const target = e.target as HTMLElement;
    const m = target.closest<HTMLElement>('[data-metric]');
    if (m) return cb.onOpenMetric(m.dataset.metric as string);
    const tab = target.closest<HTMLElement>('[data-tab]');
    if (tab) return cb.onTab(tab.dataset.tab as RelationsTab);
    const fam = target.closest<HTMLElement>('[data-family]');
    if (fam) return cb.onSelectFamily(fam.dataset.family as string);
    if (target.closest('[data-derived]')) cb.onCheckDerived();
  };
  return root;
}

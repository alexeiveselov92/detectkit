// The Families view: how the project's metrics relate (RFC 0002, the web side).
//
// One page over `GET …/relations`, from the strongest link to the weakest:
//   1. declared families (lineage): a measure's total, its slices, the ratios on it.
//      These are the only links that fold alerts into one grouped message;
//   2. metrics that read the same source table (found in the SQL, automatic);
//   3. learned links: metrics that broke together in history (`dtk correlate`);
//   4. "looks derived": pairs whose numbers move like a total and its slice but
//      declare nothing, so you can confirm them as lineage (on request: 30 days of data);
//   5. metrics with no lineage.
// Each chip carries the metric's current status and opens its detail. Read-only.

import { esc } from './format';
import type { HealthStatus, RelationsResponse } from './payload';

export interface FamiliesCallbacks {
  onOpenMetric(name: string): void;
  /** Run the 30-day "looks derived" check (re-fetches with `derived=true`). */
  onCheckDerived(): void;
  /** The metric's current status from the overview, or null while it loads. */
  statusOf(name: string): HealthStatus | null;
}

export interface FamiliesViewState {
  data: RelationsResponse | null;
  loading: boolean;
  derivedLoading: boolean;
  error: string | null;
}

function sliceLabel(slice: Record<string, string>): string {
  const keys = Object.keys(slice).sort();
  return keys.length ? keys.map((k) => `${k}=${slice[k]}`).join(', ') : 'total';
}

function pct(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v) ? '—' : `${Math.round(v * 100)}%`;
}

function chip(cb: FamiliesCallbacks, metric: string, note = '', strong = false): string {
  const st = cb.statusOf(metric);
  const dot = `<span class="dtk-fam-dot${st ? ` st-${st}` : ''}" title="${esc(st ?? 'status loading')}"></span>`;
  return (
    `<button type="button" class="dtk-ev-chip${strong ? ' role-headline' : ''}" data-metric="${esc(metric)}">` +
    `${dot}<span>${esc(metric)}</span>${note ? `<span class="dtk-ev-role">${esc(note)}</span>` : ''}</button>`
  );
}

function section(title: string, hint: string, body: string): string {
  return (
    `<section class="dtk-fam-sec"><div class="dtk-fam-h">${esc(title)}</div>` +
    `<div class="dtk-ev-muted dtk-fam-hint">${hint}</div>${body}</section>`
  );
}

/** Build the Families view into a fresh element. */
export function buildFamiliesView(st: FamiliesViewState, cb: FamiliesCallbacks): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ev dtk-fam';

  const d = st.data;
  const bar = document.createElement('div');
  bar.className = 'dtk-ev-bar';
  const count = d
    ? `${d.families.length} famil${d.families.length === 1 ? 'y' : 'ies'} · ` +
      `${d.same_source.length} shared table${d.same_source.length === 1 ? '' : 's'} · ` +
      `${d.learned.length} learned link${d.learned.length === 1 ? '' : 's'} · ` +
      `${d.unattached.length} of ${d.metrics} metrics without lineage`
    : st.loading
      ? 'Loading the metric map…'
      : '';
  bar.innerHTML = `<span class="dtk-ev-count">${esc(count)}</span>`;
  root.appendChild(bar);

  if (st.error) {
    const err = document.createElement('div');
    err.className = 'dtk-ui-banner';
    err.textContent = `Failed to load the metric map: ${st.error}`;
    root.appendChild(err);
    return root;
  }
  if (!d) return root;

  const parts: string[] = [];

  // 1. declared families
  const fams = d.families
    .map((f) => {
      const total = f.total ? chip(cb, f.total, 'total', true) : '<span class="dtk-ev-muted">no total declared</span>';
      const slices = f.members
        .filter((m) => m.metric !== f.total)
        .map((m) => chip(cb, m.metric, sliceLabel(m.slice)))
        .join('');
      const ratios = f.ratios.map((r) => chip(cb, r.metric, `ratio · ${r.role}`)).join('');
      return (
        `<div class="dtk-fam-card"><div class="dtk-fam-measure mono">${esc(f.measure)}</div>` +
        `<div class="dtk-ev-members">${total}${slices}${ratios}</div></div>`
      );
    })
    .join('');
  parts.push(
    section(
      'Families (declared lineage)',
      'A measure, its total and its slices. Anomalies in one family join one event, and with ' +
        '<code>correlation.alert_grouping</code> they arrive as one message. Declared in each metric\'s <code>lineage:</code>.',
      fams || '<div class="dtk-ev-muted">No metric declares lineage yet. The checks below suggest where to start.</div>',
    ),
  );

  // 2. same source table (a table whose readers are all one declared family adds nothing)
  const familyOf = new Map<string, string>();
  for (const f of d.families) for (const m of f.members) familyOf.set(m.metric, f.measure);
  const tables = d.same_source.filter((g) => {
    const fams = new Set(g.metrics.map((m) => familyOf.get(m) ?? `\u0000${m}`));
    return fams.size > 1;
  });
  if (tables.length) {
    const rows = tables
      .map(
        (g) =>
          `<div class="dtk-fam-row"><span class="dtk-fam-key mono">${esc(g.table)}</span>` +
          `<span class="dtk-ev-members">${g.metrics.map((m) => chip(cb, m)).join('')}</span></div>`,
      )
      .join('');
    const shared = d.shared_tables.length
      ? ` Read by most metrics, so not counted: <span class="mono">${esc(d.shared_tables.join(', '))}</span>.`
      : '';
    parts.push(
      section(
        'Read the same table (found in the SQL)',
        `Automatic. Their anomalies at the same time join one event.${shared}`,
        rows,
      ),
    );
  }

  // 3. learned links
  if (d.learned.length) {
    const rows = d.learned
      .slice()
      .sort((a, b) => (b.lift ?? 0) - (a.lift ?? 0))
      .map(
        (l) =>
          `<div class="dtk-fam-row">${chip(cb, l.metric)}<span class="dtk-ev-muted">→</span>${chip(cb, l.linked_metric)}` +
          `<span class="dtk-ev-muted">broke with it in ${pct(l.share)} of ${l.episodes} episodes` +
          `${l.lift != null ? `, ${l.lift.toFixed(1)}× chance` : ''}</span></div>`,
      )
      .join('');
    parts.push(
      section(
        'Break together (learned by dtk correlate)',
        d.learned_links_used
          ? 'Automatic, from history. These links also join events (<code>correlation.learned_links</code> is on). They never fold alerts.'
          : 'Automatic, from history. Shown for reference; set <code>correlation.learned_links: true</code> to join events by them too. They never fold alerts.',
        rows,
      ),
    );
  }

  // 4. looks derived
  let derivedBody: string;
  if (d.looks_derived === null) {
    derivedBody =
      `<button type="button" class="dtk-ui-btn" data-derived="1"${st.derivedLoading ? ' disabled' : ''}>` +
      `${st.derivedLoading ? 'Checking 30 days…' : 'Check the last 30 days'}</button>`;
  } else if (!d.looks_derived.length) {
    derivedBody = '<div class="dtk-ev-muted">Nothing found: no undeclared pair moves like a total and its slice.</div>';
  } else {
    derivedBody = d.looks_derived
      .map((p) => {
        const why =
          p.role === 'contained'
            ? `stays ≤ it at ${pct(p.contained)} of points, about ${pct(p.share)} of it`
            : `moves with it (residual correlation ${p.residual_corr != null ? p.residual_corr.toFixed(2) : '—'})`;
        return (
          `<div class="dtk-fam-row">${chip(cb, p.smaller)}<span class="dtk-ev-muted">looks like a slice of</span>` +
          `${chip(cb, p.larger)}<span class="dtk-ev-muted">${esc(why)}</span></div>`
        );
      })
      .join('');
  }
  parts.push(
    section(
      'Looks derived, not declared',
      'Pairs whose numbers behave like a total and its slice. Confirm one by declaring <code>lineage</code> on both, ' +
        'or mark it unrelated in <code>correlation.independent</code>.',
      derivedBody,
    ),
  );

  // 5. no lineage
  if (d.unattached.length) {
    parts.push(
      section(
        'No lineage',
        'These metrics join events only through a shared table or a learned link, and never fold into a grouped alert.',
        `<div class="dtk-ev-members">${d.unattached.map((m) => chip(cb, m)).join('')}</div>`,
      ),
    );
  }

  const body = document.createElement('div');
  body.className = 'dtk-fam-body';
  body.innerHTML = parts.join('');
  body.onclick = (e): void => {
    const target = e.target as HTMLElement;
    const m = target.closest<HTMLElement>('[data-metric]');
    if (m) {
      cb.onOpenMetric(m.dataset.metric as string);
      return;
    }
    if (target.closest('[data-derived]')) cb.onCheckDerived();
  };
  root.appendChild(body);
  return root;
}

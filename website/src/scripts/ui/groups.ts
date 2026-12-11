// The Groups view: alert groups, i.e. the grouped alerts a family sent as one
// message and followed across runs (RFC 0002 phase 4, `correlation.alert_grouping`).
//
// One row per group over `GET …/alert-groups`, newest opened first: open or
// closed, the family, the lead metric, when it opened and how long it ran, and
// how many members are still anomalous. Clicking a row expands the members'
// timeline (first alert, last alert, recovery); a metric opens its detail.
// Read-only on both doors.

import { esc, fmtDuration, fmtStamp } from './format';
import type { AlertGroupsResponse } from './payload';

export interface GroupsCallbacks {
  onOpenMetric(name: string): void;
  onToggleOpenOnly(): void;
  repaint(): void;
}

export interface GroupsViewState {
  data: AlertGroupsResponse | null;
  loading: boolean;
  error: string | null;
  openOnly: boolean;
  expanded: Set<string>;
}

const stamp = (iso: string | null): string => (iso ? fmtStamp(Date.parse(iso)).slice(0, 16) : '—');

/** Build the Groups view into a fresh element. */
export function buildGroupsView(st: GroupsViewState, cb: GroupsCallbacks): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ev';

  const bar = document.createElement('div');
  bar.className = 'dtk-ev-bar';
  const d = st.data;
  const count = d
    ? `${d.groups_total} alert group${d.groups_total === 1 ? '' : 's'} · ${d.open} open`
    : st.loading
      ? 'Loading alert groups…'
      : '';
  bar.innerHTML =
    `<span class="dtk-ev-count">${esc(count)}</span>` +
    `<span class="dtk-ev-toggles"><button type="button" class="dtk-ui-tag${st.openOnly ? ' on' : ''}" data-open-only="1">open only</button></span>`;
  bar.querySelector<HTMLButtonElement>('[data-open-only]')!.onclick = (): void => cb.onToggleOpenOnly();
  root.appendChild(bar);

  if (st.error) {
    const err = document.createElement('div');
    err.className = 'dtk-ui-banner';
    err.textContent = `Failed to load alert groups: ${st.error}`;
    root.appendChild(err);
    return root;
  }
  if (!d) return root;
  if (!d.groups.length) {
    const empty = document.createElement('div');
    empty.className = 'dtk-ui-empty';
    empty.innerHTML = st.openOnly
      ? 'No open alert groups.'
      : 'No alert groups in this window. Groups appear when a project sets ' +
        '<code>correlation.alert_grouping</code> and two metrics of one family alert together.';
    root.appendChild(empty);
    return root;
  }

  const list = document.createElement('div');
  list.className = 'dtk-ui-table-wrap dtk-ev-list';
  for (const g of d.groups) {
    const open = st.expanded.has(g.group_id);
    const row = document.createElement('div');
    row.className = 'dtk-ev-row' + (open ? ' open' : '');
    const live = g.status === 'open';
    const dur =
      g.duration_seconds != null && g.opened_at
        ? fmtDuration(Date.parse(g.opened_at), Date.parse(g.opened_at) + g.duration_seconds * 1000 + 1)
        : '';
    const head = document.createElement('div');
    head.className = 'dtk-ev-head';
    head.innerHTML =
      `<span class="dtk-ev-dot alerted${live ? ' live' : ''}" title="${live ? 'open' : 'closed'}"></span>` +
      `<span class="dtk-ev-when mono">${esc(stamp(g.opened_at))} → ${live ? 'now' : esc(stamp(g.closed_at))}` +
      ` <span class="dtk-ev-muted">(${esc(dur)})</span></span>` +
      `<span class="dtk-ev-members">` +
      `<button type="button" class="dtk-ev-chip role-headline" data-metric="${esc(g.lead_metric)}">` +
      `<span>${esc(g.lead_metric)}</span><span class="dtk-ev-role">lead</span></button>` +
      `<span class="dtk-ev-muted mono">family ${esc(g.family)} · ${g.member_count} metric${g.member_count === 1 ? '' : 's'}` +
      `${live ? ` · ${g.still_anomalous} still anomalous` : ''} · ${esc(g.channel)}</span></span>`;
    row.appendChild(head);

    const body = document.createElement('div');
    body.className = 'dtk-ev-body';
    if (open) {
      const rows = g.members
        .map(
          (m) =>
            `<tr><td><button type="button" class="dtk-ev-link" data-metric="${esc(m.metric)}">${esc(m.metric)}</button>` +
            `${m.metric === g.lead_metric ? ' <span class="dtk-ev-muted">lead</span>' : ''}</td>` +
            `<td class="mono">${esc(stamp(m.first_alert))}</td><td class="mono">${esc(stamp(m.last_alert))}</td>` +
            `<td class="mono">${m.recovered ? esc(stamp(m.recovered_at)) : '<b>still anomalous</b>'}</td></tr>`,
        )
        .join('');
      const hidden = g.members_out_of_scope
        ? `<div class="dtk-ev-muted">+ ${g.members_out_of_scope} member(s) outside this page's scope</div>`
        : '';
      body.innerHTML =
        `<table class="dtk-ev-detail"><thead><tr><th>metric</th><th>first alert</th><th>last alert</th>` +
        `<th>recovered</th></tr></thead><tbody>${rows}</tbody></table>${hidden}` +
        `<div class="dtk-ev-muted mono">group ${esc(g.group_id)}</div>`;
    }
    row.appendChild(body);
    row.onclick = (e): void => {
      const m = (e.target as HTMLElement).closest<HTMLElement>('[data-metric]');
      if (m) {
        cb.onOpenMetric(m.dataset.metric as string);
        return;
      }
      if (st.expanded.has(g.group_id)) st.expanded.delete(g.group_id);
      else st.expanded.add(g.group_id);
      cb.repaint();
    };
    list.appendChild(row);
  }
  root.appendChild(list);
  return root;
}

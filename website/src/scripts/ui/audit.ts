// The Audit view (RFC 0001 4c·2b): who did what on this project, newest first.
//
// The platform's `_dtk_audit_log` over `GET …/audit?limit=` (operator and up): one row
// per write action, refused and failed ones included, with the actor, the door it came
// through (web / mcp / api), the target and the outcome. Only on `dtk serve` with
// `--enable-writes`; a local `dtk ui` has no audit log. Read-only.

import { esc, fmtStamp } from './format';

export interface AuditRecord {
  audit_id: string | null;
  at: string | null;
  actor: string | null;
  via: string | null;
  action: string | null;
  target: string | null;
  params: unknown;
  result: string | null;
  detail: string | null;
  job_id: string | null;
}

export interface AuditResponse {
  project: string;
  count: number;
  records: AuditRecord[];
}

export interface AuditViewState {
  data: AuditResponse | null;
  loading: boolean;
  error: string | null;
  failuresOnly: boolean;
}

export interface AuditCallbacks {
  onToggleFailuresOnly(): void;
}

const RESULT_CLASS: Record<string, string> = { ok: 'ok', denied: 'warn', error: 'bad' };

function paramsText(params: unknown): string {
  if (params === null || params === undefined) return '';
  if (typeof params !== 'object') return String(params);
  return Object.entries(params as Record<string, unknown>)
    .filter(([, v]) => v !== null && v !== undefined && v !== '')
    .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(',') : typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
    .join(' · ');
}

/** Build the Audit view into a fresh element. */
export function buildAuditView(st: AuditViewState, cb: AuditCallbacks): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ev';

  const d = st.data;
  const rows = d ? d.records.filter((r) => !st.failuresOnly || r.result !== 'ok') : [];
  const bar = document.createElement('div');
  bar.className = 'dtk-ev-bar';
  const count = d
    ? `${rows.length} action${rows.length === 1 ? '' : 's'}${st.failuresOnly ? ' refused or failed' : ''} · newest first`
    : st.loading
      ? 'Loading the audit log…'
      : '';
  bar.innerHTML =
    `<span class="dtk-ev-count">${esc(count)}</span>` +
    `<span class="dtk-ev-toggles"><button type="button" class="dtk-ui-tag${st.failuresOnly ? ' on' : ''}" data-failures="1">refused or failed only</button></span>`;
  bar.querySelector<HTMLButtonElement>('[data-failures]')!.onclick = (): void => cb.onToggleFailuresOnly();
  root.appendChild(bar);

  if (st.error) {
    const err = document.createElement('div');
    err.className = 'dtk-ui-banner';
    err.textContent = `Failed to load the audit log: ${st.error}`;
    root.appendChild(err);
    return root;
  }
  if (!d) return root;
  if (!rows.length) {
    const empty = document.createElement('div');
    empty.className = 'dtk-ui-empty';
    empty.textContent = st.failuresOnly ? 'No refused or failed actions.' : 'No actions recorded yet.';
    root.appendChild(empty);
    return root;
  }

  const wrap = document.createElement('div');
  wrap.className = 'dtk-ui-table-wrap';
  const table = document.createElement('table');
  table.className = 'dtk-ui-table dtk-audit';
  table.innerHTML =
    '<thead><tr><th>When</th><th>Who</th><th>Via</th><th>Action</th><th>Target</th>' +
    '<th>Result</th><th>Details</th></tr></thead>';
  const body = document.createElement('tbody');
  for (const r of rows) {
    const tr = document.createElement('tr');
    const when = r.at ? fmtStamp(Date.parse(r.at)).slice(0, 19) : '—';
    const result = r.result ?? '';
    const params = paramsText(r.params);
    const job = r.job_id && !params.includes(r.job_id) ? `job ${r.job_id}` : '';
    const details = [params, r.detail ?? '', job]
      .filter(Boolean)
      .join(' — ');
    tr.innerHTML =
      `<td class="dtk-ui-mono">${esc(when)}</td>` +
      `<td>${esc(r.actor ?? 'anonymous')}</td>` +
      `<td>${esc(r.via ?? '')}</td>` +
      `<td class="dtk-ui-mono">${esc(r.action ?? '')}</td>` +
      `<td class="dtk-ui-mono">${esc(r.target ?? '')}</td>` +
      `<td><span class="dtk-audit-res ${RESULT_CLASS[result] ?? ''}">${esc(result)}</span></td>` +
      `<td class="dtk-audit-detail" title="${esc(details)}">${esc(details)}</td>`;
    body.appendChild(tr);
  }
  table.appendChild(body);
  wrap.appendChild(table);
  root.appendChild(wrap);
  return root;
}

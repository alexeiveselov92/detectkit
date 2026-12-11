// Activity (RFC 0004 phase 2): what ran, and who changed what.
//
// Running jobs first (follow, stop, open the tuner), then the job history, newest
// first, then — on `dtk serve` with writes, for operators and up — the audit log of
// every write action. It folds the old Audit view and the jobs drawer's history into
// one place. The header's jobs chip still opens the drawer for a quick look.

import { buildAuditView, type AuditViewState } from './audit';
import { esc, fmtAgo, fmtDuration, fmtStamp } from './format';
import type { JobSnapshot } from './payload';

export interface ActivityCallbacks {
  onFollow(jobId: string): void;
  /** Omitted where jobs can't be stopped: no Stop button. */
  onStop?(jobId: string): void;
  onToggleFailuresOnly(): void;
}

export interface ActivityViewState {
  /** null where this viewer can't see jobs (a read-only platform page) */
  jobs: JobSnapshot[] | null;
  /** null where there is no audit log (a local `dtk ui`, or a role below operator) */
  audit: AuditViewState | null;
  /** a local `dtk ui` keeps jobs in memory only */
  sessionOnly: boolean;
}

const RESULT_WORD: Record<JobSnapshot['status'], string> = {
  running: 'running',
  done: 'done',
  failed: 'failed',
  stopped: 'stopped',
};
const RESULT_CLASS: Record<JobSnapshot['status'], string> = {
  running: 'run',
  done: 'ok',
  failed: 'bad',
  stopped: 'warn',
};

function sectionHead(title: string, lead: string): string {
  return `<div class="dtk-act-h">${esc(title)}</div><div class="dtk-inc-lead">${lead}</div>`;
}

function jobActions(job: JobSnapshot, cb: ActivityCallbacks): HTMLElement {
  const box = document.createElement('span');
  box.className = 'dtk-act-actions';
  const log = document.createElement('button');
  log.type = 'button';
  log.className = 'dtk-ui-actionbtn';
  log.textContent = job.status === 'running' ? 'Follow log' : 'Log';
  log.onclick = (): void => cb.onFollow(job.id);
  box.appendChild(log);
  if (job.status === 'running' && cb.onStop) {
    const stop = document.createElement('button');
    stop.type = 'button';
    stop.className = 'dtk-ui-actionbtn';
    stop.textContent = 'Stop';
    stop.onclick = (): void => cb.onStop?.(job.id);
    box.appendChild(stop);
  }
  if (job.kind === 'tune' && job.url) {
    const a = document.createElement('a');
    a.className = 'dtk-ui-joblink';
    a.href = job.url;
    a.target = '_blank';
    a.rel = 'noopener';
    a.textContent = 'Open tuner';
    box.appendChild(a);
  }
  return box;
}

function jobsTable(jobs: JobSnapshot[], now: number, cb: ActivityCallbacks): HTMLElement {
  const wrap = document.createElement('div');
  wrap.className = 'dtk-ui-table-wrap';
  const table = document.createElement('table');
  table.className = 'dtk-ui-table dtk-act-table';
  table.innerHTML = '<thead><tr><th>Started</th><th>What</th><th>Result</th><th>Took</th><th></th></tr></thead>';
  const body = document.createElement('tbody');
  for (const job of jobs) {
    const tr = document.createElement('tr');
    const took = fmtDuration(job.started_at, job.finished_at ?? now);
    const exit = job.status === 'failed' && job.returncode !== null ? ` (exit ${job.returncode})` : '';
    tr.innerHTML =
      `<td class="mono" title="${esc(fmtStamp(job.started_at))} UTC">${esc(fmtAgo(now, job.started_at))}</td>` +
      `<td><span class="dtk-act-kind">${esc(job.kind)}</span> <span class="mono">${esc(job.label)}</span></td>` +
      `<td><span class="dtk-audit-res ${RESULT_CLASS[job.status]}">${esc(RESULT_WORD[job.status])}${esc(exit)}</span></td>` +
      `<td class="mono">${esc(took)}</td><td></td>`;
    (tr.lastElementChild as HTMLElement).appendChild(jobActions(job, cb));
    body.appendChild(tr);
  }
  table.appendChild(body);
  wrap.appendChild(table);
  return wrap;
}

/** Build the Activity place body (the heading is the caller's). */
export function buildActivityView(st: ActivityViewState, cb: ActivityCallbacks, now: number): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ev dtk-act';

  if (st.jobs !== null) {
    const running = st.jobs.filter((j) => j.status === 'running');
    const past = st.jobs.filter((j) => j.status !== 'running');
    const live = document.createElement('section');
    live.className = 'dtk-act-sec';
    live.innerHTML = sectionHead(
      'Running now',
      running.length ? 'Each job is the real <code>dtk</code> command, with its own pipeline lock.' : 'Nothing is running.',
    );
    if (running.length) live.appendChild(jobsTable(running, now, cb));
    root.appendChild(live);

    const hist = document.createElement('section');
    hist.className = 'dtk-act-sec';
    hist.innerHTML = sectionHead(
      'What ran',
      st.sessionOnly
        ? 'Jobs started from this page since <code>dtk ui</code> started, newest first. Runs from a scheduler or a terminal are not listed.'
        : 'Jobs started from the platform, newest first. Runs from a scheduler or a terminal are not listed.',
    );
    if (past.length) hist.appendChild(jobsTable(past, now, cb));
    else {
      const empty = document.createElement('div');
      empty.className = 'dtk-ui-empty';
      empty.innerHTML = 'No finished jobs yet. <span class="dtk-inc-muted">Start one with Run pipeline.</span>';
      hist.appendChild(empty);
    }
    root.appendChild(hist);
  }

  if (st.audit !== null) {
    const sec = document.createElement('section');
    sec.className = 'dtk-act-sec';
    sec.innerHTML = sectionHead(
      'Who changed what',
      'Every write action on this project, refused and failed ones included, with the door it came through.',
    );
    sec.appendChild(buildAuditView(st.audit, { onToggleFailuresOnly: cb.onToggleFailuresOnly }));
    root.appendChild(sec);
  }
  return root;
}

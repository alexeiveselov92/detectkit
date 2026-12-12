// The incident page (RFC 0004): one incident, read top to bottom.
//
// `?incident=<id>` opens it (the range in `?from=&to=` is the window the id was
// found in). A title that says what broke, one sentence, four facts, then three
// numbered sections: how far each metric fell (an SVG of every member's gap from
// its own expected value — so metrics on different scales share one axis), what
// happened in order (each step with the reason under it), and what was unusual at
// the same time without being part of it. Read-only; the data comes from
// `…/events/<id>` (the members, edges, neighbours), `…/events/<id>/deviation`
// (the lines) and `…/alert-groups` (what was sent).

import { esc, fmtDuration, fmtStamp } from './format';
import { ROLE_LABEL, edgeReason, pctDev, sentSummary, steps } from './incidents';
import type { AlertGroup, DeviationMember, DeviationResponse, EventDetail, EventSummary } from './payload';

export interface IncidentPageDeps {
  loadDetail(id: string): Promise<EventDetail>;
  loadDeviation(id: string): Promise<DeviationResponse | null>;
  loadGroups(): Promise<AlertGroup[]>;
  onBack(): void;
  onOpenMetric(name: string): void;
  onOpenIncident(id: string): void;
  /** Offer "Add to this family" for a neighbour that declares no lineage (editors only). */
  canJoinFamily?(metric: string): boolean;
  /** Open the neighbour's Settings with `lineage: {measure}` filled in, to review and save. */
  onAddToFamily?(metric: string, measure: string): void;
}

/** One colour per member, from the theme (status reds stay for "out of range"). */
const LINE_COLORS = ['--clay', '--st-error', '--accent-green', '--st-nodata', '--muted', '--clay-700'];

const ms = (iso: string): number => Date.parse(iso);
const hm = (t: number): string => fmtStamp(t).slice(11, 16);
const plural = (n: number, one: string, many = one + 's'): string => `${n} ${n === 1 ? one : many}`;

/** The title: the headline metric and what it did, then how many came with it. */
function titleText(d: EventDetail): string {
  const head = d.members.find((m) => m.metric === d.headline) ?? d.members[0];
  const verb =
    head?.kind === 'no_data' ? 'stopped reporting' : head?.direction === 'down' ? 'fell' : head?.direction === 'up' ? 'rose' : 'moved';
  const others = d.metric_count - 1;
  return `${d.headline} ${verb}${others > 0 ? `, with ${plural(others, 'related metric')}` : ''}`;
}

function statusHtml(d: EventDetail): string {
  if (!d.alerted) return '<span class="dtk-inc-st blip">No alert</span>';
  return d.open ? '<span class="dtk-inc-st live">Open</span>' : '<span class="dtk-inc-st over">Over</span>';
}

function lastingText(d: EventDetail): string {
  if (d.end === d.start) return d.open ? 'one point so far' : 'one point';
  const span = fmtDuration(ms(d.start), (d.open ? Date.now() : ms(d.end)) + 1);
  return d.open ? `${span} so far` : span;
}

/** "eu −37%": the member's gap at the deepest point inside the incident. */
function peak(m: DeviationMember, a: number, b: number): { t: number; v: number } | null {
  let best: { t: number; v: number } | null = null;
  for (const [t, v] of m.points) {
    if (v === null || t < a || t > b) continue;
    if (!best || Math.abs(v) > Math.abs(best.v)) best = { t, v };
  }
  return best;
}

/** A tick step for the gap axis: 5/10/20/25/50% … so 3–6 lines land on it. */
function gapStep(span: number): number {
  for (const s of [0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5]) if (span / s <= 6) return s;
  return 10;
}

/** §1's figure: every member's gap from expected, the incident shaded, alerts marked. */
export function deviationSvg(dev: DeviationResponse, colorOf: (metric: string) => string): string {
  const W = 960;
  const H = 300;
  const L = 52;
  const R = 112;
  const T = 26;
  const B = 30;
  const x0 = ms(dev.from);
  const x1 = Math.max(ms(dev.to), x0 + 1);
  const a = ms(dev.start);
  const b = dev.open ? x1 : ms(dev.end);
  let lo = 0;
  let hi = 0;
  for (const m of dev.members) {
    for (const [, v] of m.points) {
      if (v === null || !Number.isFinite(v)) continue;
      lo = Math.min(lo, v);
      hi = Math.max(hi, v);
    }
  }
  // never flatter than ±10%, and a little air above and below
  lo = Math.min(lo * 1.12, -0.1);
  hi = Math.max(hi * 1.12, 0.1);
  const sx = (t: number): number => L + ((t - x0) / (x1 - x0)) * (W - L - R);
  const sy = (v: number): number => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const parts: string[] = [];

  // the incident
  parts.push(
    `<rect class="dtk-dev-span" x="${sx(a).toFixed(1)}" y="${T}" width="${Math.max(2, sx(b) - sx(a)).toFixed(1)}" height="${H - T - B}"/>`,
  );
  // gap gridlines and labels
  const step = gapStep(hi - lo);
  for (let g = Math.ceil(lo / step) * step; g <= hi + 1e-9; g += step) {
    if (Math.abs(g) < 1e-9) continue;
    const y = sy(g).toFixed(1);
    parts.push(`<line class="dtk-dev-grid" x1="${L}" x2="${W - R}" y1="${y}" y2="${y}"/>`);
    parts.push(`<text class="dtk-dev-tick" x="${L - 6}" y="${y}" dy="3" text-anchor="end">${esc(pctDev(g))}</text>`);
  }
  // expected = 0%
  const y0 = sy(0).toFixed(1);
  parts.push(`<line class="dtk-dev-zero" x1="${L}" x2="${W - R}" y1="${y0}" y2="${y0}"/>`);
  parts.push(`<text class="dtk-dev-tick" x="${L - 6}" y="${y0}" dy="3" text-anchor="end">0%</text>`);
  parts.push(`<text class="dtk-dev-note" x="${W - R + 6}" y="${y0}" dy="3">expected</text>`);

  // time axis
  const long = x1 - x0 > 2 * 86400_000;
  for (let i = 0; i <= 5; i++) {
    const t = x0 + ((x1 - x0) * i) / 5;
    const label = long ? fmtStamp(t).slice(5, 16).replace('T', ' ') : hm(t);
    parts.push(
      `<text class="dtk-dev-tick" x="${sx(t).toFixed(1)}" y="${H - 10}" text-anchor="${i === 0 ? 'start' : i === 5 ? 'end' : 'middle'}">${esc(label)}</text>`,
    );
  }

  // one line per member, broken at gaps; dots inside the incident; the end label
  const labels: { y: number; text: string; color: string }[] = [];
  for (const m of dev.members) {
    const color = colorOf(m.metric);
    let d = '';
    let pen = false;
    const dots: string[] = [];
    for (const [t, v] of m.points) {
      if (v === null || !Number.isFinite(v)) {
        pen = false;
        continue;
      }
      const X = sx(t).toFixed(1);
      const Y = sy(v).toFixed(1);
      d += `${pen ? 'L' : 'M'}${X} ${Y}`;
      pen = true;
      if (t >= a && t <= b && m.points.length <= 400) dots.push(`<circle cx="${X}" cy="${Y}" r="2.6"/>`);
    }
    if (d) parts.push(`<path class="dtk-dev-line" d="${d}" style="stroke:${color}"/>`);
    if (dots.length) parts.push(`<g style="fill:${color}">${dots.join('')}</g>`);
    const p = peak(m, a, b);
    if (p) labels.push({ y: sy(p.v), text: `${m.metric} ${pctDev(p.v)}`, color });
  }
  // end labels down the right edge, nudged apart so they never overlap
  labels.sort((p, q) => p.y - q.y);
  let last = -Infinity;
  for (const lab of labels) {
    const y = Math.max(lab.y, last + 13);
    last = y;
    const short = lab.text.length > 18 ? `…${lab.text.slice(-17)}` : lab.text;
    parts.push(
      `<text class="dtk-dev-end" x="${W - R + 6}" y="${y.toFixed(1)}" dy="3" style="fill:${lab.color}">${esc(short)}</text>`,
    );
  }
  // alert markers along the top; one label per cluster so they never overlap
  let lastLabel = -Infinity;
  for (const t of dev.alerts) {
    if (t < x0 || t > x1) continue;
    const X = sx(t);
    parts.push(
      `<path class="dtk-dev-alert" d="M${(X - 5).toFixed(1)} ${T - 12}L${(X + 5).toFixed(1)} ${T - 12}L${X.toFixed(1)} ${T - 3}Z"/>`,
    );
    if (X - lastLabel > 90) {
      parts.push(`<text class="dtk-dev-note" x="${(X + 8).toFixed(1)}" y="${T - 4}">alert sent</text>`);
      lastLabel = X;
    }
  }
  return (
    `<svg class="dtk-dev-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="How far each metric moved from its expected value">` +
    parts.join('') +
    `</svg>`
  );
}

/** "Why they are in one incident": the distinct links that joined the members. */
function whyTogether(d: EventDetail): string {
  const reasons: string[] = [];
  const seen = new Set<string>();
  for (const e of d.edges) {
    const r = edgeReason(e);
    if (!seen.has(r)) {
      seen.add(r);
      reasons.push(r);
    }
  }
  if (!reasons.length) return d.metric_count > 1 ? 'They broke in the same window.' : 'One metric, on its own.';
  const text = reasons.join('; ');
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}

function section(n: number, title: string, lead: string, body: string): string {
  return (
    `<section class="dtk-ip-sec"><h2 class="dtk-ip-h2"><span class="dtk-inc-num">${n}</span>${esc(title)}</h2>` +
    (lead ? `<p class="dtk-ip-lead">${lead}</p>` : '') +
    `${body}</section>`
  );
}

function pageHtml(
  d: EventDetail,
  dev: DeviationResponse | null,
  groups: AlertGroup[],
  canJoin: (metric: string) => boolean = () => false,
): string {
  const color = new Map<string, string>();
  d.members.forEach((m, i) => color.set(m.metric, `var(${LINE_COLORS[i % LINE_COLORS.length]})`));
  const colorOf = (metric: string): string => color.get(metric) ?? 'var(--muted)';
  const asSummary = d as unknown as EventSummary;
  const sent = sentSummary(asSummary, groups);
  const first = d.members.reduce((p, q) => (ms(q.start) < ms(p.start) ? q : p), d.members[0]);
  const summary =
    d.metric_count > 1
      ? `${plural(d.metric_count, 'metric')} left their expected range together, starting ${hm(ms(first.start))} UTC with ${first.metric}. Sent: ${sent}.`
      : `${d.headline} left its expected range at ${hm(ms(d.start))} UTC. Sent: ${sent}.`;
  const facts =
    `<dl class="dtk-ip-facts">` +
    `<div><dt>Started</dt><dd class="mono">${esc(fmtStamp(ms(d.start)).slice(0, 16))}</dd></div>` +
    `<div><dt>Lasting</dt><dd class="mono">${esc(lastingText(d))}</dd></div>` +
    `<div><dt>Metrics</dt><dd class="mono">${d.metric_count}</dd></div>` +
    `<div><dt>Messages sent</dt><dd class="mono">${esc(sent)}</dd></div>` +
    `</dl>`;

  const legend = d.members
    .map((m) => {
      const role = m.metric === d.headline ? 'broke first' : ROLE_LABEL[m.role] ?? m.role;
      const move = m.kind === 'no_data' ? 'no data' : pctDev(m.deviation);
      return (
        `<li><span class="dtk-ip-swatch" style="background:${colorOf(m.metric)}"></span>` +
        `<button type="button" class="dtk-ev-link mono" data-metric="${esc(m.metric)}">${esc(m.metric)}</button>` +
        `<span class="dtk-inc-muted">${esc(role)}, ${esc(hm(ms(m.start)))}${move ? ` · ${esc(move)}` : ''}${m.alerted ? ' · alerted' : ''}</span></li>`
      );
    })
    .join('');
  const chart = dev && dev.members.some((m) => m.points.some(([, v]) => v !== null))
    ? deviationSvg(dev, colorOf)
    : '<div class="dtk-ip-nochart dtk-inc-muted">No expected values were stored around this incident, so there is no gap to draw. Open a metric for its values.</div>';
  const s1 = section(
    1,
    d.members.some((m) => m.direction === 'down') && !d.members.some((m) => m.direction === 'up')
      ? 'How far each metric fell'
      : 'How far each metric moved',
    'The gap from each metric’s own expected value, so metrics on different scales share one axis. The shaded part is the incident.',
    `<figure class="dtk-ip-fig">${chart}<figcaption><ul class="dtk-ip-legend">${legend}</ul>` +
      `<p class="dtk-ip-why"><b>Why they are in one incident.</b> ${esc(whyTogether(d))}</p></figcaption></figure>`,
  );

  const log = steps(d, groups)
    .map((s, i) => {
      const dot = i === 0 ? 'var(--st-anomaly)' : s.what.includes('recovered') ? 'var(--st-recovery)' : 'var(--clay)';
      return (
        `<li><span class="dtk-ip-at mono">${esc(fmtStamp(s.at).slice(5, 16))}</span>` +
        `<span class="dtk-ip-dot" style="background:${dot}"></span>` +
        `<div><div class="dtk-ip-what">${s.what}</div><div class="dtk-inc-why">${s.why}</div></div></li>`
      );
    })
    .join('');
  const s2 = section(2, 'What happened, in order', '', `<ol class="dtk-ip-log">${log}</ol>`);

  // the incident's family (a lineage edge names its measure): a neighbour can join it
  const family = d.edges.find((e) => e.reason === 'lineage' && e.measure)?.measure ?? null;
  const seen = new Set<string>();
  const near = d.also_anomalous
    .filter((n) => (seen.has(n.metric) ? false : (seen.add(n.metric), true)))
    .map(
      (n) =>
        `<div class="dtk-ip-near"><div><button type="button" class="dtk-ev-link mono" data-metric="${esc(n.metric)}">${esc(n.metric)}</button>` +
        ` <span class="dtk-inc-muted">${n.kind === 'no_data' ? 'stopped reporting' : 'out of range'}, ` +
        `${esc(fmtStamp(ms(n.start)).slice(5, 16))} → ${esc(hm(ms(n.end)))}</span></div>` +
        `<div class="dtk-inc-muted">No declared family, shared table or learned link joins it to these metrics.</div>` +
        (n.event ? `<button type="button" class="dtk-ip-open" data-event="${esc(n.event)}">Open that incident →</button>` : '') +
        (family && canJoin(n.metric)
          ? `<button type="button" class="dtk-ip-open" data-join="${esc(n.metric)}" data-measure="${esc(family)}">` +
            `Add to the ${esc(family)} family →</button>`
          : '') +
        `</div>`,
    )
    .join('');
  const s3 = near
    ? section(
        3,
        'Unusual at the same time, but not part of it',
        'These broke in the same window with nothing that connects them to this incident, so they stay separate.',
        near,
      )
    : '';

  return (
    `<header class="dtk-ip-head"><div class="dtk-ip-titlerow"><h1 class="dtk-ip-title">${esc(titleText(d))}</h1>${statusHtml(d)}</div>` +
    `<p class="dtk-ip-summary">${esc(summary)}</p>${facts}</header>` +
    s1 +
    s2 +
    s3
  );
}

/** Build the incident page; it fills itself in as its three reads land. */
export function buildIncidentPage(id: string, deps: IncidentPageDeps): HTMLElement {
  const root = document.createElement('div');
  root.className = 'dtk-ip';
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'dtk-back';
  back.textContent = '← Incidents';
  back.onclick = (): void => deps.onBack();
  root.appendChild(back);
  const body = document.createElement('div');
  body.innerHTML = '<div class="dtk-inc-muted">Loading the incident…</div>';
  root.appendChild(body);

  body.onclick = (e): void => {
    const target = e.target as HTMLElement;
    const join = target.closest<HTMLElement>('[data-join]');
    if (join && deps.onAddToFamily) {
      deps.onAddToFamily(join.dataset.join as string, join.dataset.measure as string);
      return;
    }
    const metric = target.closest<HTMLElement>('[data-metric]');
    if (metric) {
      deps.onOpenMetric(metric.dataset.metric as string);
      return;
    }
    const other = target.closest<HTMLElement>('[data-event]');
    if (other) deps.onOpenIncident(other.dataset.event as string);
  };

  void (async (): Promise<void> => {
    try {
      const [detail, dev, groups] = await Promise.all([
        deps.loadDetail(id),
        deps.loadDeviation(id).catch(() => null),
        deps.loadGroups().catch(() => [] as AlertGroup[]),
      ]);
      body.innerHTML = pageHtml(detail, dev, groups, (m) => deps.canJoinFamily?.(m) ?? false);
    } catch (e) {
      body.innerHTML =
        `<div class="dtk-ui-banner">Could not open this incident: ${esc((e as Error).message)}</div>` +
        '<p class="dtk-inc-muted">An incident is found within the time range; widen the range or go back to the list.</p>';
    }
  })();
  return root;
}

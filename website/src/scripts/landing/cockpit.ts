// The landing's small live cockpit: 30 days of an hourly metric, the last 7 in view.
// One pure function draws the chart and counts the alerts for a threshold and a
// seasonality setting; the page renders it once at build time and again in the
// browser on every change, so the first paint and the live version can't differ.

const N = 720;
const X0 = 30;
const Y0 = 26;
const Y1 = 222;
const MY0 = 256;
const MY1 = 288;
const SIGMA = 0.207; // spread of the residuals once the hour of day is accounted for
const SIGMA_FLAT = 1.1; // spread of the raw values: the daily swing counts as noise

const wave = (i: number) =>
  2.1 + 1.05 * Math.sin(((i - 8) / 24) * 2 * Math.PI) - (Math.floor(i / 24) % 7 > 4 ? 0.35 : 0);
const noise = (i: number) =>
  0.14 * Math.sin(i * 2.7) + 0.11 * Math.sin(i * 5.9 + 2) + 0.08 * Math.sin(i * 11.3);

// real incidents: start hour and peak, in sigmas above the usual value for that hour
const INCIDENTS: [number, number][] = [[70, 12], [214, 7], [388, 9], [622, 5], [668, 15]];
const SHAPE = [0.5, 0.82, 1, 0.9, 0.7, 0.45, 0.28];
// lone blips that mean nothing: hour and size
const BLIPS: [number, number][] = [[131, 2.5], [288, -2.2], [337, 2.8], [470, 2.0], [606, 3.4], [645, 2.4]];

const values = Array.from({ length: N }, (_, i) => wave(i) + noise(i));
for (const [at, peak] of INCIDENTS) SHAPE.forEach((s, k) => (values[at + k] = wave(at + k) + s * peak * SIGMA));
for (const [at, size] of BLIPS) values[at] = wave(at) + size * SIGMA;

const r1 = (n: number) => n.toFixed(1);
const Y = (v: number) => Y1 - (Math.max(0, Math.min(6, v)) / 6) * (Y1 - Y0);
const MY = (v: number) => MY1 - (v / 6) * (MY1 - MY0);

export interface Cockpit {
  svg: string;
  alerts: number;
  falseAlerts: number;
  caught: number;
  incidents: number;
}

// `narrow` is the phone layout: five days in a 360-wide box, so the text stays readable
export function cockpit(threshold: number, byHour: boolean, narrow = false): Cockpit {
  const shown = narrow ? 5 : 7;
  const x1 = narrow ? 352 : 628;
  const from = N - shown * 24;
  const X = (i: number) => X0 + ((i - from) / (shown * 24 - 1)) * (x1 - X0);
  const MX = (i: number) => X0 + (i / (N - 1)) * (x1 - X0);
  const center = (i: number) => (byHour ? wave(i) : 2);
  const half = threshold * (byHour ? SIGMA : SIGMA_FLAT);
  const isAnomaly = (i: number) => Math.abs(values[i] - center(i)) > half;

  // an alert is a run of anomalies; a gap of two hours or less continues it
  const alerts: { at: number; end: number; valid: boolean }[] = [];
  for (let i = 0; i < N; i++) {
    if (!isAnomaly(i)) continue;
    const last = alerts[alerts.length - 1];
    if (last && i - last.end <= 3) last.end = i;
    else alerts.push({ at: i, end: i, valid: false });
  }
  const hits = (at: number) => alerts.filter((a) => a.end >= at && a.at < at + SHAPE.length);
  for (const [at] of INCIDENTS) for (const a of hits(at)) a.valid = true;
  const caught = INCIDENTS.filter(([at]) => hits(at).length > 0).length;

  const view = Array.from({ length: shown * 24 }, (_, k) => from + k);
  const upper = view.map((i) => `${r1(X(i))},${r1(Y(center(i) + half))}`);
  const lower = view.map((i) => `${r1(X(i))},${r1(Y(center(i) - half))}`);
  const mark = (x: number, valid: boolean) =>
    `<path class="${valid ? 'ck-mark-ok' : 'ck-mark-false'}" d="M${r1(x - 5)} ${Y0 - 10} h10 l-5 8 z"/>`;

  const grid = [0, 2, 4, 6]
    .map(
      (v) =>
        `<line class="hc-grid" x1="${X0}" y1="${r1(Y(v))}" x2="${x1}" y2="${r1(Y(v))}"/>` +
        `<text class="ck-tick" x="${X0 - 8}" y="${r1(Y(v) + 3)}" text-anchor="end">${v}%</text>`,
    )
    .join('');
  const days = Array.from(
    { length: shown },
    (_, d) => `<text class="ck-tick" x="${r1(X(from + d * 24))}" y="${Y1 + 15}">06-${20 - shown + d}</text>`,
  ).join('');
  // incidents stay on the chart whether or not the detector catches them
  const spans = INCIDENTS.filter(([at]) => at >= from)
    .map(([at]) => {
      const cls = hits(at).length ? 'ck-span' : 'ck-span ck-span-missed';
      return `<rect class="${cls}" x="${r1(X(at - 1))}" y="${Y0}" width="${r1(X(at + 7) - X(at - 1))}" height="${Y1 - Y0}" rx="3"/>`;
    })
    .join('');
  const seen = alerts.filter((a) => a.at >= from);

  const svg =
    grid +
    days +
    spans +
    `<path class="hc-band" d="M${upper.join(' L')} L${[...lower].reverse().join(' L')} Z"/>` +
    `<path class="hc-bound" d="M${upper.join(' L')}"/><path class="hc-bound" d="M${lower.join(' L')}"/>` +
    `<path class="hc-line" d="M${view.map((i) => `${r1(X(i))},${r1(Y(values[i]))}`).join(' L')}"/>` +
    view.filter(isAnomaly).map((i) => `<circle class="hc-anom" cx="${r1(X(i))}" cy="${r1(Y(values[i]))}" r="2.8"/>`).join('') +
    seen.map((a) => mark(X(a.at), a.valid)).join('') +
    `<rect class="ck-mini-bg" x="${X0}" y="${MY0}" width="${x1 - X0}" height="${MY1 - MY0}"/>` +
    `<path class="ck-mini" d="M${values.map((v, i) => `${r1(MX(i))},${r1(MY(v))}`).filter((_, i) => i % 2 === 0).join(' L')}"/>` +
    alerts
      .map((a) => `<line class="${a.valid ? 'ck-mini-ok' : 'ck-mini-false'}" x1="${r1(MX(a.at))}" y1="${MY0}" x2="${r1(MX(a.at))}" y2="${MY1}"/>`)
      .join('') +
    INCIDENTS.filter(([at]) => !hits(at).length)
      .map(([at]) => `<line class="ck-mini-missed" x1="${r1(MX(at))}" y1="${MY0}" x2="${r1(MX(at))}" y2="${MY1}"/>`)
      .join('') +
    `<rect class="ck-win" x="${r1(MX(from))}" y="${MY0}" width="${r1(x1 - MX(from))}" height="${MY1 - MY0}"/>`;

  return {
    svg,
    alerts: alerts.length,
    falseAlerts: alerts.filter((a) => !a.valid).length,
    caught,
    incidents: INCIDENTS.length,
  };
}

export const catchText = (c: Cockpit) => `caught ${c.caught} of ${c.incidents}`;
export const falseText = (c: Cockpit) =>
  c.alerts ? `false alerts ${c.falseAlerts} of ${c.alerts}` : 'no alerts';
export const ckYaml = (threshold: number, byHour: boolean) =>
  `<span class="k">type</span>: <span class="s">mad</span>\n<span class="k">params</span>:\n` +
  `  <span class="k">threshold</span>: <span class="n">${threshold.toFixed(1)}</span>` +
  `\n  <span class="k">seasonality_components</span>: ${byHour ? '[<span class="s">hour</span>]' : '[]'}`;

export function verdictText(c: Cockpit, byHour: boolean): string {
  const missed = c.incidents - c.caught;
  if (!byHour && missed) {
    const which = c.caught ? `${missed} of ${c.incidents} incidents` : 'the incidents';
    return `Without the hour of day, the daily swing hides ${which}.`;
  }
  if (missed) return `${missed} ${missed === 1 ? 'incident' : 'incidents'} missed. Lower the threshold.`;
  if (c.falseAlerts) {
    return `Every incident caught, with ${c.falseAlerts} false ${c.falseAlerts === 1 ? 'alert' : 'alerts'}. Raise the threshold.`;
  }
  return 'Every incident caught, nothing false.';
}

export function mountCockpit(root: HTMLElement | null): void {
  const range = root?.querySelector<HTMLInputElement>('#ck-threshold');
  const hour = root?.querySelector<HTMLButtonElement>('#ck-hour');
  if (!root || !range || !hour) return;
  const at = (name: string) => root.querySelector(`[data-ck="${name}"]`)!;
  const phone = matchMedia('(max-width: 560px)');
  let queued = 0;
  const draw = () => {
    queued = 0;
    const threshold = Number(range.value);
    const byHour = hour.getAttribute('aria-pressed') === 'true';
    const c = cockpit(threshold, byHour, phone.matches);
    at('svg').setAttribute('viewBox', phone.matches ? '0 0 360 296' : '0 0 640 296');
    at('svg').innerHTML = c.svg;
    at('value').textContent = threshold.toFixed(1);
    at('caught').textContent = catchText(c);
    at('caught').classList.toggle('ck-chip-good', c.caught === c.incidents);
    at('caught').classList.toggle('ck-chip-bad', c.caught < c.incidents);
    at('false').textContent = falseText(c);
    at('false').classList.toggle('ck-chip-good', c.caught > 0 && c.falseAlerts === 0);
    at('verdict').textContent = verdictText(c, byHour);
    at('yaml').innerHTML = ckYaml(threshold, byHour);
    range.style.setProperty('--at', `${((threshold - 1.5) / 6.5) * 100}%`);
  };
  const queue = () => (queued ||= requestAnimationFrame(draw));
  range.addEventListener('input', queue);
  hour.addEventListener('click', () => {
    hour.setAttribute('aria-pressed', String(hour.getAttribute('aria-pressed') !== 'true'));
    queue();
  });
  phone.addEventListener('change', queue);
  draw(); // a reload can restore a moved slider
}

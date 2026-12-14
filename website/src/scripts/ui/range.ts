// The time range control (RFC 0004 phase 2b), shared by every place that reads a range.
//
// One state — a TimeRange — drives the reads (as the server's window grammar, see
// detectkit/control/time_range.py), the address (`?from=&to=`) and the button's words
// ("Last 7 days"; the exact dates in its tooltip). Beside the button: ‹ › move the range by its own
// length, Zoom out doubles it, and Live shows when it ends now (the page then refreshes
// every minute). The popover has quick ranges, a context row (around the open
// incident), one text field ("12h", "yesterday", "8 Dec 14:00 – 18:00"), from/to fields
// ("now − 7d" or a date) and the three most recent ranges. Every time is UTC, like every
// stamp on these pages.

import { esc } from './format';

export type TimeRange =
  | { kind: 'all' }
  /** the last `seconds`, ending now (live) */
  | { kind: 'last'; seconds: number }
  /** a fixed start; `end` null = now (live) */
  | { kind: 'abs'; start: number; end: number | null };

const MIN = 60;
const HOUR = 3600;
const DAY = 86400;
const WEEK = 7 * DAY;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export const QUICK: { label: string; range: () => TimeRange }[] = [
  { label: '1h', range: () => ({ kind: 'last', seconds: HOUR }) },
  { label: '6h', range: () => ({ kind: 'last', seconds: 6 * HOUR }) },
  { label: '24h', range: () => ({ kind: 'last', seconds: DAY }) },
  { label: '3d', range: () => ({ kind: 'last', seconds: 3 * DAY }) },
  { label: '7d', range: () => ({ kind: 'last', seconds: 7 * DAY }) },
  { label: '30d', range: () => ({ kind: 'last', seconds: 30 * DAY }) },
  { label: '90d', range: () => ({ kind: 'last', seconds: 90 * DAY }) },
  { label: 'Today', range: () => dayRange(0, true) },
  { label: 'Yesterday', range: () => dayRange(-1, false) },
  { label: 'All', range: () => ({ kind: 'all' }) },
];

function startOfUtcDay(ms: number): number {
  const d = new Date(ms);
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
}

/** The UTC day `offset` days from today; `live` keeps today open to now. */
export function dayRange(offset: number, live: boolean, now = Date.now()): TimeRange {
  const start = startOfUtcDay(now) + offset * DAY * 1000;
  return { kind: 'abs', start, end: live ? null : start + DAY * 1000 };
}

// ---- words ---------------------------------------------------------------------------

/** "7d" / "6h" / "90min" / "2w": the duration in the server grammar's shortest exact unit. */
export function durationText(seconds: number): string {
  if (seconds % WEEK === 0 && seconds >= 2 * WEEK && seconds % (30 * DAY) !== 0) return `${seconds / WEEK}w`;
  // a day reads as 24h, the server's old preset (and the cache's warm window)
  if (seconds % DAY === 0 && seconds > DAY) return `${seconds / DAY}d`;
  if (seconds % HOUR === 0) return `${seconds / HOUR}h`;
  return `${Math.max(1, Math.round(seconds / MIN))}min`;
}

/**
 * A length the chart's zoom produced, rounded to what a person would type: whole days
 * from two days, whole hours from two hours, else whole minutes ("42 days", never
 * "60474 minutes").
 */
export function readableSeconds(seconds: number): number {
  if (seconds >= 2 * DAY) return Math.round(seconds / DAY) * DAY;
  if (seconds >= 2 * HOUR) return Math.round(seconds / HOUR) * HOUR;
  return Math.max(MIN, Math.round(seconds / MIN) * MIN);
}

/** "7 days" / "6 hours" / "1 hour" / "90 minutes"; an odd length reads rounded ("~42 days"). */
export function durationWords(seconds: number): string {
  const unit = (n: number, one: string): string => `${n} ${one}${n === 1 ? '' : 's'}`;
  if (seconds % DAY === 0 && seconds > DAY) return unit(seconds / DAY, 'day');
  if (seconds % HOUR === 0) return unit(seconds / HOUR, 'hour');
  if (seconds >= 2 * DAY) return `~${unit(Math.round(seconds / DAY), 'day')}`;
  if (seconds >= 2 * HOUR) return `~${unit(Math.round(seconds / HOUR), 'hour')}`;
  return unit(Math.max(1, Math.round(seconds / MIN)), 'minute');
}

/** "4 Dec 15:00" (UTC; the year only when it isn't this one, the time only when not 00:00 or forced). */
export function stampWords(ms: number, now = Date.now(), withTime = true): string {
  const d = new Date(ms);
  const year = d.getUTCFullYear() === new Date(now).getUTCFullYear() ? '' : ` ${d.getUTCFullYear()}`;
  const hm = `${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}${year}${withTime ? ` ${hm}` : ''}`;
}

export function isLive(r: TimeRange): boolean {
  return r.kind === 'last' || (r.kind === 'abs' && r.end === null);
}

/** [start, end] in ms for a bounded range (end = now when live); null for All. */
export function bounds(r: TimeRange, now = Date.now()): [number, number] | null {
  if (r.kind === 'all') return null;
  if (r.kind === 'last') return [now - r.seconds * 1000, now];
  return [r.start, r.end ?? now];
}

/** The button's words: "Last 7 days", "Today", "Yesterday" or "8 Dec 14:00 → 18:00".
 *  A range that ends now in words says only that: its dates live in the tooltip. */
export function rangeLabel(r: TimeRange, now = Date.now()): string {
  if (r.kind === 'all') return 'All history';
  if (r.kind === 'last') return `Last ${durationWords(r.seconds)}`;
  const today = startOfUtcDay(now);
  if (r.end === null && r.start === today) return 'Today';
  if (r.end !== null && r.end - r.start === DAY * 1000 && r.start === today - DAY * 1000) return 'Yesterday';
  return rangeSpan(r, now);
}

/** The exact span, in UTC: "4 Dec 15:00 → now" (the button's tooltip). */
export function rangeSpan(r: TimeRange, now = Date.now()): string {
  if (r.kind === 'all') return 'All history';
  const [a, b] = bounds(r, now) as [number, number];
  const sameDay = startOfUtcDay(a) === startOfUtcDay(b);
  const end = r.kind === 'last' ? null : r.end;
  const right = end === null ? 'now' : sameDay ? stampWords(b, now).split(' ').pop() : stampWords(b, now);
  return `${stampWords(a, now)} → ${right} (UTC)`;
}

// ---- the server grammar and the address ----------------------------------------------

function isoMinute(ms: number): string {
  return new Date(ms).toISOString().slice(0, 16);
}

/** The `window` the reads take (detectkit/control/time_range.py). */
export function windowText(r: TimeRange): string {
  if (r.kind === 'all') return 'all';
  if (r.kind === 'last') return durationText(r.seconds);
  return `${isoMinute(r.start)}..${r.end === null ? 'now' : isoMinute(r.end)}`;
}

/** `?from=&to=`: `from` is `all`, `now-7d` or a UTC minute; `to` is `now` or a UTC minute. */
export function toQuery(r: TimeRange): { from: string; to: string | null } {
  if (r.kind === 'all') return { from: 'all', to: null };
  if (r.kind === 'last') return { from: `now-${durationText(r.seconds)}`, to: null };
  return { from: isoMinute(r.start), to: r.end === null ? null : isoMinute(r.end) };
}

/** The range an address holds (`?from=&to=`, or the older `?window=`); null if none. */
export function fromQuery(params: URLSearchParams, now = Date.now()): TimeRange | null {
  const from = params.get('from');
  if (from) {
    if (from === 'all') return { kind: 'all' };
    const to = params.get('to');
    const start = parseInstant(from, now);
    const end = to && to !== 'now' ? parseInstant(to, now) : null;
    if (start === null || (to && to !== 'now' && end === null)) return null;
    if (/^now\s*[-−]/.test(from.trim()) && end === null) return { kind: 'last', seconds: Math.round((now - start) / 1000) };
    if (end !== null && end <= start) return null;
    return { kind: 'abs', start, end };
  }
  const window = params.get('window');
  return window ? fromWindowText(window, now) : null;
}

/** A server-grammar window back into a range (the boot's initial window, old links). */
export function fromWindowText(text: string, now = Date.now()): TimeRange | null {
  if (text === 'all') return { kind: 'all' };
  const d = parseDuration(text);
  if (d !== null) return { kind: 'last', seconds: d };
  if (text.includes('..')) {
    const [a, b] = text.split('..');
    const start = parseInstant(a, now);
    const end = b === 'now' ? null : parseInstant(b, now);
    if (start === null || (b !== 'now' && end === null)) return null;
    return { kind: 'abs', start, end };
  }
  return null;
}

// ---- typing a range --------------------------------------------------------------------

/** "12h" / "3d" / "2w" / "90min" / "90m" → seconds; null otherwise. */
export function parseDuration(text: string): number | null {
  const m = /^\s*(\d+)\s*(min|m|h|d|w)\s*$/i.exec(text);
  if (!m) return null;
  const n = Number(m[1]);
  const unit = m[2].toLowerCase();
  const sec = unit === 'w' ? WEEK : unit === 'd' ? DAY : unit === 'h' ? HOUR : MIN;
  return n > 0 ? n * sec : null;
}

const MONTH_INDEX: Record<string, number> = Object.fromEntries(MONTHS.map((m, i) => [m.toLowerCase(), i]));

/**
 * One instant, UTC: "now", "now - 7d", "2026-12-08", "2026-12-08 14:00",
 * "2026-12-08T14:00Z", "8 Dec", "8 Dec 14:00", "8 Dec 2026 14:00", "14:00" (today).
 * `base` is the day a bare time ("18:00") falls on.
 */
export function parseInstant(text: string, now = Date.now(), base?: number): number | null {
  const t = text.trim().replace(/\s+/g, ' ');
  if (/^now$/i.test(t)) return now;
  const rel = /^now ?[-−] ?(.+)$/i.exec(t);
  if (rel) {
    const d = parseDuration(rel[1]);
    return d === null ? null : now - d * 1000;
  }
  let m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2}))?)?Z?$/.exec(t);
  if (m) {
    return Date.UTC(+m[1], +m[2] - 1, +m[3], m[4] ? +m[4] : 0, m[5] ? +m[5] : 0, m[6] ? +m[6] : 0);
  }
  m = /^(\d{1,2}) ([A-Za-z]{3})[a-z]*(?: (\d{4}))?(?: (\d{1,2}):(\d{2}))?$/.exec(t);
  if (m) {
    const month = MONTH_INDEX[m[2].toLowerCase()];
    if (month === undefined) return null;
    const year = m[3] ? +m[3] : new Date(now).getUTCFullYear();
    return Date.UTC(year, month, +m[1], m[4] ? +m[4] : 0, m[5] ? +m[5] : 0);
  }
  m = /^(\d{1,2}):(\d{2})$/.exec(t);
  if (m) return startOfUtcDay(base ?? now) + (+m[1] * HOUR + +m[2] * MIN) * 1000;
  return null;
}

/** The one text field: "12h", "today", "yesterday", "8 Dec 14:00 – 18:00", "8 Dec – 10 Dec". */
export function parseRangeText(text: string, now = Date.now()): TimeRange | null {
  const t = text.trim();
  if (!t) return null;
  if (/^all$/i.test(t)) return { kind: 'all' };
  if (/^today$/i.test(t)) return dayRange(0, true, now);
  if (/^yesterday$/i.test(t)) return dayRange(-1, false, now);
  const d = parseDuration(t.replace(/^last\s+/i, ''));
  if (d !== null) return { kind: 'last', seconds: d };
  const parts = t.split(/\s*(?:–|—|\.\.| - | to )\s*/);
  if (parts.length === 2) {
    const start = parseInstant(parts[0], now);
    if (start === null) return null;
    const end = /^now$/i.test(parts[1]) ? null : parseInstant(parts[1], now, start);
    if (end === null && !/^now$/i.test(parts[1])) return null;
    // "8 Dec – 10 Dec" means through the end of the 10th
    const endMs = end !== null && !/\d:\d/.test(parts[1]) ? end + DAY * 1000 : end;
    if (endMs !== null && endMs <= start) return null;
    return { kind: 'abs', start, end: endMs !== null && endMs >= now ? null : endMs };
  }
  const one = parseInstant(t, now);
  if (one !== null) {
    // a single day means that whole day
    const hasTime = /\d:\d/.test(t);
    return hasTime ? { kind: 'abs', start: one, end: null } : { kind: 'abs', start: one, end: one + DAY * 1000 >= now ? null : one + DAY * 1000 };
  }
  return null;
}

// ---- moving the range ------------------------------------------------------------------

/** Move by the range's own length: -1 back, +1 forward (a range reaching now becomes live). */
export function shift(r: TimeRange, dir: -1 | 1, now = Date.now()): TimeRange {
  const b = bounds(r, now);
  if (!b) return r;
  const len = b[1] - b[0];
  const start = b[0] + dir * len;
  const end = b[1] + dir * len;
  if (end >= now) return r.kind === 'last' ? r : { kind: 'last', seconds: Math.round(len / 1000) };
  return { kind: 'abs', start, end };
}

/** Double the range around its middle; a live range stays live and doubles back. */
export function zoomOut(r: TimeRange, now = Date.now()): TimeRange {
  if (r.kind === 'all') return r;
  if (r.kind === 'last') return { kind: 'last', seconds: r.seconds * 2 };
  const [a, b] = bounds(r, now) as [number, number];
  const half = (b - a) / 2;
  const end = r.end === null ? null : b + half;
  return { kind: 'abs', start: a - half, end: end !== null && end >= now ? null : end };
}

export function sameRange(a: TimeRange, b: TimeRange): boolean {
  return windowText(a) === windowText(b);
}

// ---- recent ranges -----------------------------------------------------------------------

const RECENT_KEY = 'dtk-ranges';

export function readRecent(): TimeRange[] {
  try {
    const raw = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]') as string[];
    return raw.map((t) => fromWindowText(t)).filter((r): r is TimeRange => r !== null).slice(0, 3);
  } catch {
    return [];
  }
}

export function rememberRange(r: TimeRange): void {
  try {
    const t = windowText(r);
    const raw = (JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]') as string[]).filter((x) => x !== t);
    localStorage.setItem(RECENT_KEY, JSON.stringify([t, ...raw].slice(0, 3)));
  } catch {
    // storage off: no recent list
  }
}

// ---- the control -------------------------------------------------------------------------

export interface RangeContext {
  label: string;
  range: TimeRange;
}

export interface RangeControlHandle {
  el: HTMLElement;
  get(): TimeRange;
  set(r: TimeRange): void;
  /** Repaint the words and the tooltip (its "→ now" start moves with the clock). */
  refresh(): void;
}

export interface RangeControlOptions {
  initial: TimeRange;
  onChange(r: TimeRange): void;
  /** The context row, when the page has one (around the open incident). */
  context?(): RangeContext | null;
}

export function buildRangeControl(opts: RangeControlOptions): RangeControlHandle {
  let range = opts.initial;
  const el = document.createElement('div');
  el.className = 'dtk-range';

  const back = button('‹', 'dtk-range-step', 'Move back by the range’s length');
  const label = button('', 'dtk-range-btn', 'Choose a range');
  label.setAttribute('aria-haspopup', 'dialog');
  const fwd = button('›', 'dtk-range-step', 'Move forward by the range’s length');
  const zoom = button('Zoom out', 'dtk-range-zoom', 'Double the range');
  const live = button('', 'dtk-range-live', '');
  el.append(back, label, fwd, zoom, live);

  const pop = document.createElement('div');
  pop.className = 'dtk-range-pop';
  pop.setAttribute('role', 'dialog');
  pop.hidden = true;
  el.appendChild(pop);

  function button(text: string, cls: string, title: string): HTMLButtonElement {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = cls;
    b.textContent = text;
    if (title) b.title = title;
    return b;
  }

  function paint(): void {
    label.innerHTML = `<span class="dtk-range-words">${esc(rangeLabel(range))}</span><span class="dtk-range-caret">▾</span>`;
    label.title = rangeSpan(range);
    const bounded = range.kind !== 'all';
    back.disabled = !bounded;
    fwd.disabled = !bounded || isLive(range);
    zoom.disabled = !bounded;
    const on = isLive(range);
    live.classList.toggle('on', on);
    live.innerHTML = on ? '<span class="dtk-range-dot"></span>Live' : 'Go live';
    live.title = on ? 'The range ends now; the page refreshes every minute' : 'Jump to the same length ending now';
    live.disabled = range.kind === 'all';
  }

  function commit(r: TimeRange): void {
    close();
    if (sameRange(r, range)) return;
    range = r;
    rememberRange(r);
    paint();
    opts.onChange(r);
  }

  back.onclick = (): void => commit(shift(range, -1));
  fwd.onclick = (): void => commit(shift(range, 1));
  zoom.onclick = (): void => commit(zoomOut(range));
  live.onclick = (): void => {
    if (isLive(range)) return;
    const b = bounds(range);
    if (b) commit({ kind: 'last', seconds: Math.round((b[1] - b[0]) / 1000) });
  };
  label.onclick = (): void => (pop.hidden ? open() : close());

  function close(): void {
    pop.hidden = true;
    label.setAttribute('aria-expanded', 'false');
  }

  function open(): void {
    const ctx = opts.context?.() ?? null;
    const recent = readRecent().filter((r) => !sameRange(r, range));
    const q = toQuery(range);
    pop.innerHTML =
      `<div class="dtk-range-sec"><div class="dtk-range-h">Quick ranges</div><div class="dtk-range-quick">` +
      QUICK.map((x, i) => {
        const on = sameRange(x.range(), range) ? ' class="on" aria-pressed="true"' : '';
        return `<button type="button" data-quick="${i}"${on}>${esc(x.label)}</button>`;
      }).join('') +
      `</div></div>` +
      (ctx
        ? `<div class="dtk-range-sec"><button type="button" class="dtk-range-ctx" data-ctx="1">${esc(ctx.label)}` +
          `<span>${esc(rangeLabel(ctx.range))}</span></button></div>`
        : '') +
      `<div class="dtk-range-sec"><label class="dtk-range-h" for="dtk-range-text">Type a range</label>` +
      `<input id="dtk-range-text" class="dtk-range-input" type="text" autocomplete="off" spellcheck="false" ` +
      `placeholder="12h, yesterday, 8 Dec 14:00 – 18:00"><div class="dtk-range-err" hidden></div></div>` +
      `<div class="dtk-range-sec dtk-range-ft"><label><span>From</span><input class="dtk-range-input" data-from ` +
      `value="${esc(q.from === 'all' ? '' : q.from.replace(/^now-/, 'now − ').replace('T', ' '))}" placeholder="now − 7d"></label>` +
      `<label><span>To</span><input class="dtk-range-input" data-to value="${esc(q.to ? q.to.replace('T', ' ') : 'now')}" placeholder="now"></label>` +
      `<button type="button" class="dtk-range-apply">Apply</button></div>` +
      (recent.length
        ? `<div class="dtk-range-sec"><div class="dtk-range-h">Recent</div>` +
          recent.map((r, i) => `<button type="button" class="dtk-range-recent" data-recent="${i}">${esc(rangeLabel(r))}</button>`).join('') +
          `</div>`
        : '') +
      `<div class="dtk-range-note">Times are UTC.</div>`;
    const err = pop.querySelector<HTMLElement>('.dtk-range-err')!;
    const text = pop.querySelector<HTMLInputElement>('#dtk-range-text')!;
    text.onkeydown = (e): void => {
      if (e.key !== 'Enter') return;
      const r = parseRangeText(text.value);
      if (r) commit(r);
      else {
        err.hidden = false;
        err.textContent = 'Try 12h, 3d, 2w, yesterday, or 8 Dec 14:00 – 18:00.';
      }
    };
    const fromIn = pop.querySelector<HTMLInputElement>('[data-from]')!;
    const toIn = pop.querySelector<HTMLInputElement>('[data-to]')!;
    const apply = (): void => {
      const now = Date.now();
      const start = parseInstant(fromIn.value, now);
      const toText = toIn.value.trim() || 'now';
      const end = /^now$/i.test(toText) ? null : parseInstant(toText, now, start ?? now);
      if (start === null || (end === null && !/^now$/i.test(toText)) || (end !== null && end <= start)) {
        err.hidden = false;
        err.textContent = 'From takes “now − 7d” or a date; To takes “now” or a later date.';
        return;
      }
      const rel = /^now ?[-−]/i.test(fromIn.value.trim()) && end === null;
      commit(rel ? { kind: 'last', seconds: Math.round((now - start) / 1000) } : { kind: 'abs', start, end });
    };
    pop.querySelector<HTMLButtonElement>('.dtk-range-apply')!.onclick = apply;
    for (const inp of [fromIn, toIn]) inp.onkeydown = (e): void => void (e.key === 'Enter' && apply());
    pop.onclick = (e): void => {
      const t = e.target as HTMLElement;
      const quick = t.closest<HTMLElement>('[data-quick]');
      if (quick) return commit(QUICK[Number(quick.dataset.quick)].range());
      if (t.closest('[data-ctx]') && ctx) return commit(ctx.range);
      const rec = t.closest<HTMLElement>('[data-recent]');
      if (rec) commit(recent[Number(rec.dataset.recent)]);
    };
    pop.hidden = false;
    label.setAttribute('aria-expanded', 'true');
    text.focus();
  }

  document.addEventListener('mousedown', (e) => {
    if (!pop.hidden && !el.contains(e.target as Node)) close();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !pop.hidden) {
      close();
      label.focus();
    }
  });

  paint();
  return {
    el,
    get: () => range,
    set(r: TimeRange): void {
      range = r;
      paint();
    },
    refresh: paint,
  };
}

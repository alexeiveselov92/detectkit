// Stat tiles row — client-side aggregates computed from the overview rows.
// Mirrors the "dataviz-tile" look used across the report/tune pages: a big
// JetBrains Mono number, a muted label, on a thin-bordered dark surface card.

import { effectiveLagSeconds, esc, fmtInt, fmtLag, fmtPct, fmtPerDay, fmtPerWeek } from './format';
import type { OverviewMetric } from './payload';

function tile(value: string, label: string, sub?: string, opts?: { warn?: boolean; err?: boolean }): string {
  const cls = 'dtk-ui-tile' + (opts?.err ? ' err' : '');
  const subCls = opts?.warn ? 'dtk-ui-tile-sub warn' : 'dtk-ui-tile-sub';
  return (
    `<div class="${cls}">` +
    `<div class="dtk-ui-tile-val">${esc(value)}</div>` +
    `<div class="dtk-ui-tile-label">${esc(label)}</div>` +
    (sub ? `<div class="${subCls}">${esc(sub)}</div>` : '') +
    `</div>`
  );
}

/**
 * Build the stat tiles row from the overview metric rows that have landed so
 * far (the cockpit fetches stats incrementally — see ui.ts's `loadOverview` —
 * so this is called on every landing with a growing/shrinking `rows`, not
 * once with a complete monolithic payload).
 */
export function buildTiles(rows: OverviewMetric[]): HTMLElement {
  const wrap = document.createElement('div');
  wrap.className = 'dtk-ui-tiles';

  // enabled/total is config-derived and correct even for rows whose stats are
  // still loading; every OTHER aggregate must only count landed rows (a
  // pending row's zeroed stats would read as "fresh metric with no alerts",
  // and its null last_point would wrongly count as stale).
  const total = rows.length;
  const enabled = rows.filter((m) => m.enabled).length;
  const landed = rows.filter((m) => !m.pending);

  let anomalySum = 0;
  let noDataSum = 0;
  let perDaySum = 0;
  let havePerDay = false;
  let perWeekSum = 0;
  let havePerWeek = false;
  for (const m of landed) {
    anomalySum += m.alerts.anomaly;
    noDataSum += m.alerts.no_data;
    if (m.alerts.per_day !== null) {
      perDaySum += m.alerts.per_day;
      havePerDay = true;
    }
    if (m.enabled && m.alerts.per_week != null) {
      perWeekSum += m.alerts.per_week;
      havePerWeek = true;
    }
  }
  // Label-free status counts (control/health.py) — the headline: which
  // monitors are "failing" now, which are noisy, which never speak.
  const byStatus = (s: string): OverviewMetric[] => landed.filter((m) => m.health?.status === s);
  const alertingNow = byStatus('alerting');
  const noisy = byStatus('noisy').sort((a, b) => (b.alerts.per_week ?? 0) - (a.alerts.per_week ?? 0));
  const quiet = byStatus('quiet');
  const names = (ms: OverviewMetric[]): string | undefined =>
    ms.length === 0 ? undefined : ms.slice(0, 2).map((m) => m.name).join(', ') + (ms.length > 2 ? ` +${ms.length - 2}` : '');

  // Stale = enabled metric whose freshness reads amber/red (lag > 2x interval,
  // or no datapoint at all yet). Disabled metrics are intentionally quiet and
  // don't count. The configured data-maturity delay (`loading_delay`) is
  // netted out first — the loader holds the newest interval back on purpose,
  // so only lag beyond the delay signals staleness (mirrors table.ts).
  const stale: Array<{ m: OverviewMetric; lag: number }> = [];
  for (const m of landed) {
    if (!m.enabled) continue;
    if (m.last_point === null) {
      stale.push({ m, lag: Infinity });
      continue;
    }
    const effLag = effectiveLagSeconds(m.lag_seconds, m.loading_delay_seconds, m.interval_seconds);
    if (effLag !== null && m.interval_seconds > 0 && effLag > 2 * m.interval_seconds) {
      stale.push({ m, lag: effLag });
    }
  }
  stale.sort((a, b) => b.lag - a.lag);
  const staleSub =
    stale.length === 0
      ? undefined
      : `worst: ${stale[0].m.name}${Number.isFinite(stale[0].lag) ? ` (${fmtLag(stale[0].lag)})` : ' (no data)'}`;

  const rateSub = havePerWeek
    ? `${fmtInt(anomalySum)} in window` + (noDataSum ? ` · ${fmtInt(noDataSum)} no-data` : '')
    : undefined;
  wrap.innerHTML =
    tile(`${enabled}/${total}`, 'Metrics', 'enabled / total') +
    tile(fmtInt(alertingNow.length), 'Alerting now', names(alertingNow), {
      warn: alertingNow.length > 0,
      err: alertingNow.length > 0,
    }) +
    tile(
      havePerWeek ? fmtPerWeek(perWeekSum) : fmtInt(anomalySum),
      havePerWeek ? 'Alerts a week' : 'Alerts in window',
      havePerWeek ? rateSub : havePerDay ? fmtPerDay(perDaySum) : undefined,
    ) +
    tile(fmtInt(noisy.length), 'Noisy metrics', noisy.length ? `worst: ${noisy[0].name}` : undefined, {
      warn: noisy.length > 0,
    }) +
    tile(fmtInt(quiet.length), 'Quiet', 'no alert in the window') +
    tile(fmtInt(stale.length), 'Stale metrics', staleSub, { warn: stale.length > 0, err: stale.length > 0 });

  // Labeled quality aggregates — only shown when at least one metric carries
  // ground-truth incidents.
  const labeled = landed.filter((m) => m.quality !== null);
  if (labeled.length > 0) {
    let caughtSum = 0;
    let inWindowSum = 0;
    let falseSum = 0;
    let anomalyEventSum = 0;
    let maxBudget = 0;
    for (const m of labeled) {
      const q = m.quality;
      if (!q) continue;
      caughtSum += q.caught;
      inWindowSum += q.incidents_in_window;
      falseSum += q.false_alerts;
      anomalyEventSum += m.alerts.anomaly;
      if (m.budget > maxBudget) maxBudget = m.budget;
    }
    const recall = inWindowSum > 0 ? caughtSum / inWindowSum : null;
    const fdr = anomalyEventSum > 0 ? falseSum / anomalyEventSum : null;
    const overBudget = fdr !== null && maxBudget > 0 && fdr > maxBudget;
    wrap.innerHTML +=
      tile(fmtPct(recall), 'Labeled recall', `only ${labeled.length} labeled metric(s)`) +
      tile(fmtPct(fdr), 'False-alert rate', overBudget ? `▲ over ${fmtPct(maxBudget)} budget` : undefined, {
        warn: overBudget,
      });
  }

  return wrap;
}

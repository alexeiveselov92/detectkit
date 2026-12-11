// The theme toggle and the redraw hook the report / tune / ui bundles share
// (RFC 0004 phase 1). The state machine lives in theme-core.ts.
//
// The toggle mounts only on an app shell (<html data-dtk-shell>, set by the boot
// script). The website's playground runs the same tune bundle under its own
// site-wide theme switch, so there the bundle neither adds a toggle nor touches
// data-theme.

import { SHELL_ATTR, THEME_EVENT, readPref, setPref, type ThemePref } from './theme-core';

const ORDER: ThemePref[] = ['system', 'light', 'dark'];
const LABEL: Record<ThemePref, string> = { system: 'Auto', light: 'Light', dark: 'Dark' };
const TITLE: Record<ThemePref, string> = {
  system: 'Theme: follows your system. Click for light.',
  light: 'Theme: light. Click for dark.',
  dark: 'Theme: dark. Click to follow your system.',
};

// 14px stroke icons; currentColor follows the button's text colour.
const SVG_OPEN =
  '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
  'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
const ICON: Record<ThemePref, string> = {
  system: SVG_OPEN + '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor"/></svg>',
  light:
    SVG_OPEN +
    '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
  dark: SVG_OPEN + '<path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/></svg>',
};

let styled = false;
function injectToggleStyle(): void {
  if (styled) return;
  styled = true;
  const st = document.createElement('style');
  st.setAttribute('data-dtk-theme', '');
  st.textContent =
    '.dtk-theme-toggle{display:inline-flex;align-items:center;gap:6px;height:28px;padding:0 10px;' +
    'border:1px solid var(--border);border-radius:7px;background:var(--surface);color:var(--muted);' +
    'font-family:var(--sans);font-size:12px;font-weight:600;cursor:pointer;line-height:1;flex:0 0 auto;}' +
    '.dtk-theme-toggle:hover{color:var(--ink);border-color:var(--border-strong,var(--border));}' +
    '.dtk-theme-toggle:focus-visible{outline:2px solid var(--clay);outline-offset:1px;}';
  document.head.appendChild(st);
}

/** True on a page whose theme the bundle owns (an app shell, not the website). */
export function isAppShell(): boolean {
  return document.documentElement.hasAttribute(SHELL_ATTR);
}

/**
 * A button that cycles Auto → Light → Dark. Returns null off an app shell and
 * inside a frame, so a caller can `if (btn) bar.appendChild(btn)`.
 */
export function themeToggle(): HTMLButtonElement | null {
  if (!isAppShell()) return null;
  // Framed (the dashboard's report overlay): the parent page owns the switch, and
  // the frame follows it through the `storage` event.
  try {
    if (window.self !== window.top) return null;
  } catch {
    return null;
  }
  injectToggleStyle();
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'dtk-theme-toggle';
  const paint = (): void => {
    const pref = readPref();
    btn.innerHTML = ICON[pref] + '<span>' + LABEL[pref] + '</span>';
    btn.title = TITLE[pref];
    btn.setAttribute('aria-label', TITLE[pref]);
  };
  paint();
  btn.addEventListener('click', () => {
    const next = ORDER[(ORDER.indexOf(readPref()) + 1) % ORDER.length];
    setPref(next);
    paint();
  });
  // Another tab or the parent page changed it: keep the label true.
  window.addEventListener('storage', paint);
  return btn;
}

/** Run *cb* whenever the resolved theme changes (canvas charts redraw). */
export function onThemeChange(cb: () => void): () => void {
  const h = (): void => cb();
  window.addEventListener(THEME_EVENT, h);
  return () => window.removeEventListener(THEME_EVENT, h);
}

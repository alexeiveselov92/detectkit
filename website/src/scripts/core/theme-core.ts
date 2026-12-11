// The light/dark theme of the self-contained app pages (`dtk ui`, `dtk tune`,
// `dtk run --report`), RFC 0004 phase 1.
//
// The person's choice is a *preference* — 'system' | 'light' | 'dark' — kept in
// localStorage under THEME_KEY ('system' is stored as no key). The *resolved*
// theme ('light' | 'dark') goes on <html data-theme>, which tokens.css keys on.
// <html data-theme-pref> carries the preference so the toggle can show it.
//
// install() runs from a tiny boot script in each page's <head> (built from
// theme-boot.ts), before first paint, so a dark page never flashes light. It
// also follows the OS when the preference is 'system', and the `storage` event,
// so the dashboard's report iframe and other open tabs change together.
// Every change dispatches THEME_EVENT on window; canvas charts listen and redraw.
//
// No ESM-only APIs: this module is bundled into the boot IIFE and into the
// report/tune/ui bundles.

export type ThemePref = 'system' | 'light' | 'dark';
export type Theme = 'light' | 'dark';

export const THEME_KEY = 'dtk-theme';
export const THEME_EVENT = 'dtk-themechange';
/** Set on <html> by install(): this page owns its theme (an app shell, not the website). */
export const SHELL_ATTR = 'data-dtk-shell';

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null; // file:// in some browsers, or storage disabled
  }
}

export function readPref(): ThemePref {
  let v: string | null = null;
  try {
    v = storage()?.getItem(THEME_KEY) ?? null;
  } catch {
    v = null;
  }
  return v === 'light' || v === 'dark' ? v : 'system';
}

function systemTheme(): Theme {
  try {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  } catch {
    return 'light';
  }
}

export function resolveTheme(pref: ThemePref): Theme {
  return pref === 'system' ? systemTheme() : pref;
}

/** Put *pref* on <html> and tell listeners if the resolved look changed. */
function commit(pref: ThemePref): Theme {
  const root = document.documentElement;
  const theme = resolveTheme(pref);
  const before = root.getAttribute('data-theme');
  root.setAttribute('data-theme', theme);
  root.setAttribute('data-theme-pref', pref);
  if (before !== null && before !== theme) {
    try {
      window.dispatchEvent(new CustomEvent(THEME_EVENT, { detail: { theme, pref } }));
    } catch {
      /* very old engines: the page still re-themes through CSS */
    }
  }
  return theme;
}

/** Apply the stored preference. */
export function applyTheme(): Theme {
  return commit(readPref());
}

/** Store *pref* (best effort) and apply it to this page. */
export function setPref(pref: ThemePref): void {
  try {
    const s = storage();
    if (pref === 'system') s?.removeItem(THEME_KEY);
    else s?.setItem(THEME_KEY, pref);
  } catch {
    /* not persisted; still applied to this page */
  }
  commit(pref);
}

/** The boot: mark the page as an app shell, apply the theme, follow changes. */
export function install(): void {
  document.documentElement.setAttribute(SHELL_ATTR, '');
  applyTheme();
  try {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onOs = (): void => {
      if (readPref() === 'system') applyTheme();
    };
    if (mq.addEventListener) mq.addEventListener('change', onOs);
    else if (mq.addListener) mq.addListener(onOs);
  } catch {
    /* no matchMedia: the stored choice still applies */
  }
  window.addEventListener('storage', (e: StorageEvent) => {
    if (e.key === null || e.key === THEME_KEY) applyTheme();
  });
}

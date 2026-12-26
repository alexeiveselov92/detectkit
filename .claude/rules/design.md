# Design & brand

detectkit's visual identity — colors, type, and theming. The **canonical
sources live in the repo** (no external design files needed):

- `website/src/styles/brand.css` — the design **tokens** as CSS custom
  properties (used by the docs site and the marketing landing).
- `website/brand/Detectkit Brand.dc.html` — the full **brand guide** (logo
  usage, color directions, typography, alert styling, landing layouts).
- `website/src/assets/logo.svg`, `website/public/favicon.svg`,
  `website/src/components/Logo.astro` — the logo / wordmark assets.
- `website/public/bot-icon.png` — the **alert bot avatar** (raster brand mark
  on a clay tile), served at `https://dtk.pipelab.dev/bot-icon.png` and used as
  the default `icon_url` for Slack/Mattermost/webhook channels (see
  `detectkit/alerting/channels/branding.py`). Regenerate from the logo geometry
  with `node website/scripts/make-bot-icon.mjs` if the brand mark changes.

`brand.css` is derived **verbatim** from the brand guide — keep the two in sync
if either changes.

## Color tokens

The base palette (`:root` in `brand.css`), theme-independent:

| Token | Hex | Role |
|---|---|---|
| `--clay` | `#d15b36` | Primary brand / accent |
| `--clay-700` | `#b4471f` | Darker accent (hover/pressed) |
| `--ink` | `#1b1916` | Primary text / near-black |
| `--muted` | `#6e675b` | Secondary text |
| `--faint` | `#9a9384` | Tertiary text / hints |
| `--paper` | `#f5f1e8` | Warm page background (light) |
| `--surface` | `#fbf9f3` | Raised surface (light) |
| `--border` | `#e6e0d4` | Hairlines / dividers (light) |
| `--term-bg` | `#211e1a` | Terminal / dark surface |
| `--term-border` | `#332f29` | Dark surface border |
| `--term-text` | `#c9c2b4` | Text on dark surfaces |
| `--accent-green` | `#2e9e73` | Positive accent |

### Status colors (semantic)

These map alert states to color and are kept **in sync with the alert channel
rendering** (`detectkit/alerting/channels/webhook.py`), so dashboards and
notifications read the same way:

| Token | Hex | Meaning |
|---|---|---|
| `--st-recovery` | `#36a64f` | Recovery / all-clear |
| `--st-nodata` | `#f0ad4e` | No-data alert |
| `--st-anomaly` | `#d63232` | Anomaly alert |
| `--st-error` | `#5a7a8c` | Pipeline error |

## Typography

- **`--sl-font`** — `Schibsted Grotesk` (UI, headings, body), with a
  system-sans fallback stack.
- **`--sl-font-mono`** — `JetBrains Mono` (code, terminal, metrics), with a
  monospace fallback stack.

Both are loaded from Google Fonts in `website/astro.config.mjs`.

## Theming

The site ships **two themes**, both built from the tokens above:

- **Dark** (default) — terminal surfaces (`--term-*`) with the clay accent.
- **Light** (`:root[data-theme='light']`) — a warm "paper" theme
  (`--paper` / `--surface`).

Starlight's color variables (`--sl-color-*`) are mapped from the brand palette
in `brand.css` for each theme — change a brand token there and both the docs
chrome and the landing follow. Code blocks stay on a dark theme in both modes
(`expressiveCode.themes: ['github-dark']` in `astro.config.mjs`) to match the
terminal aesthetic.

## The landing (`website/src/pages/index.astro` + `styles/landing.css`)

- **Structure.** Full-width `.section` bands with a `.wrap` inside; every second one
  is `.sec-alt` (`--band`, one step darker than the page in both themes) and one is
  `.sec-slab` (dark in both; it re-maps the tokens locally). The numbered eyebrows
  (01 Declare … 06 Ask) follow the user's path; a new feature joins the section it
  belongs to instead of adding another one.
- **Small text** uses `--accent-text`, `--ok-text`, `--bad-text`, `--term-dim` and the
  landing's own `--faint`: each is 4.5:1 or better on its surface. White text sits on
  `--clay-deep`, not `--clay`. Shadows are `--lift` (black), never mixed from `--ink`,
  which is near-white in dark.
- **Charts** (hero, detectors) are computed in the frontmatter, so the numbers in the
  copy, the chart and the messages must agree. The detector corridors use each
  detector's own statistic over a trailing window. The hero loop is CSS only, and
  `prefers-reduced-motion` shows its last frame.
- **The cockpit is live.** `src/scripts/landing/cockpit.ts` is one pure function that
  draws the chart and counts the alerts; the page calls it at build time and again in
  the browser when the threshold or the seasonality changes (and in a narrow layout on
  phones). It is a sketch on made-up data, not the detector port: that is `/playground/`.
- **Widths.** The hero stacks and the header folds into the menu at 940px, the detector
  card and the cockpit stack at 900px, phones start at 560px. Check 320, 390, 820, 900, 1024 and 1440
  after a layout change.
- **Fonts.** `Schibsted Fallback` is Arial scaled to the brand font's width, so the page
  doesn't jump when the web font arrives. Re-measure it if the brand font changes.
- **Screenshots** in `website/public/shots/` are the real `dtk ui` on a synthetic
  project (1280×760 at 1.5x, WebP, a light and a dark one each). Retake them when the
  UI changes visibly. Never shoot a real project. `public/og.png` (1200×630) is the
  dark hero.
- `landing.css` is also loaded by `/playground/`: check that page after a change.

## The app pages (`dtk ui`, `dtk tune`, `dtk run --report`)

The self-contained app pages have their **own** token file, derived from
`brand.css`: `website/src/styles/tokens.css` (RFC 0004 phase 1, v0.95.0). It is
the one colour source for all three pages and their `dtk serve` twins; no bundle
or HTML shell carries a palette.

- **Themes.** `:root` is the light theme (paper), `:root[data-theme='dark']` the
  dark one (a warm near-black, not the terminal blue-black). The brand names
  (`--paper`, `--surface`, `--ink`, `--muted`, `--faint`, `--border`, `--clay`,
  `--clay-700`) are themed, the same way `landing.css` remaps them, so CSS written
  against them follows the theme. Semantic names: `--bg`, `--text`,
  `--text-strong`, `--surface-2`, `--border-strong`, `--on-clay`, `--shadow`,
  `--scrim`.
- **Accent.** `--clay` fills (buttons, the current tab, markers); `--clay-700` is
  accent *text* and hover (darker clay in light, lighter in dark, ≥4.5:1 both).
- **Status.** `--st-*` keep one value in both themes (they match the channels).
  For status as **text** use `--st-*-text` (darkened in light, lightened in dark).
- **Terminals.** `--term-*` stay dark in both themes: logs, the YAML/SQL editors,
  the config echo. In dark they sit below the page (`#141210`) so they read as wells.
- **Charts.** Canvas code reads tokens at paint time through `core/canvas.ts`
  `token()`: `--chart-bg`, `--chart-dim` (out-of-view fog), `--chart-shade`
  (warm-up), `--chart-hover`, `--chart-handle`. Each has a fallback to the old dark
  value, so the website's charts (which define none of them) are unchanged.
- **Delivery.** `website/scripts/gen-theme-asset.mjs` (first step of
  `npm run build:bundles`) copies `tokens.css` and builds `core/theme-boot.ts` into
  `detectkit/reporting/assets/{tokens.css,theme-boot.js}`; `reporting/theme.py`
  `theme_head()` inlines both into every shell's `<head>`. CI fails on a stale copy.
- **The toggle** (`core/theme.ts` `themeToggle()`) cycles Auto → Light → Dark and
  keeps the choice in `localStorage['dtk-theme']` (Auto = no key). The boot script
  sets `<html data-theme>` before first paint and follows the OS and the `storage`
  event, so the dashboard's report iframe and other tabs switch together; a change
  fires `dtk-themechange` and the canvases repaint (`onThemeChange`). The toggle
  mounts only on an app shell and never inside a frame.

## Using the tokens

- In the website, reference the CSS variables directly
  (`color: var(--clay)`), never hardcode hex — that keeps theming and the
  landing consistent. The same holds for the app bundles: every colour is a
  `tokens.css` variable.
- For anything outside CSS (slides, diagrams, external dashboards), copy the hex
  values from the tables above; they are the single source of truth alongside
  the brand guide.

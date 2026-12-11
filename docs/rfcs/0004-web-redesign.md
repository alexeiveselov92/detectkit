# RFC 0004 · Web redesign: four places, one metric page, light and dark

**Status:** Shipped v0.99.0 · **Epic:** #226 (themes) · **Cases:** —

## Problem

The web surfaces grew one feature at a time, and it shows the first time someone
opens them on a real project.

1. **The tabs are named after the implementation, not after a question.** The
   dashboard header reads *Metrics · Events · Groups · Families · Audit*. *Metrics*
   and *Audit* are clear. The other three are RFC 0002 terms:
   - *Events* are streaks of anomalies across related metrics;
   - *Groups* are the grouped alert messages that were sent;
   - *Families* are the lineage map, the shared source tables and the learned links.

   A first-time user can't tell them apart or say why each exists. *Events* and
   *Groups* show two halves of one story: what broke, and what was sent about it.
2. **No page says what it is for.** The Families view opens with chips, a floating
   "no total declared", a metric that appears in two families with no link
   between them, a table name glued to the chips and a full-width "Check the last
   30 days" bar. Nothing on the page explains what to do with it.
3. **The themes disagree.** The dashboard is dark (`ui/style.ts`). The tune
   cockpit and the report are light (`report/tune/style.ts`, `report.ts`). Each
   HTML shell copies its own tokens, so going from the dashboard to tune flips
   the screen from dark to light. There is no toggle and no `prefers-color-scheme`
   (issue #226).
4. **A metric is spread over three places.** The dashboard opens a metric as an
   iframe overlay of the report. Tuning is a separate page (`/tune/<p>/<m>`).
   Editing is a third surface (the Builder). There is no single URL for a metric
   that can be shared.
5. **There is no phone layout and no install.** The CSS for small screens is
   minimal, and there is no manifest. Yet the main use from a phone is real: an
   alert arrives, and someone opens the link to see whether it matters.

## Prior art

- **An internal reference app**, built by the same author (a React + Vite reporting
  hub). We take from it:
  - one global token file, with a light theme and a dark one;
  - the toggle sets `data-theme` on `<html>`, keeps the choice in `localStorage`
    and starts from `prefers-color-scheme`;
  - one accent, kept for what a person acts on and for the headline number;
  - a sticky header, and below 720 px a bottom dock and a filters sheet;
  - filters held in the URL;
  - empty states of one sentence plus a hint;
  - a PWA that is only a manifest, icons and a `theme-color` meta, with **no
    service worker** (an explicit choice: stale dashboards are worse than none).
- **A personal task app** by the same author, for phone patterns:
  - 44 px touch targets;
  - safe-area padding on fixed bars;
  - a bottom bar painted in the page colour so it runs into the system strip;
  - colour that never carries meaning alone.
- **Grafana and Datadog** split *alerting* from *dashboards*. Their incident views
  (Grafana OnCall, Datadog Incidents) put what broke, the timeline and the
  notifications on one page. That is the merge we want for Events + Groups.

What we don't take: a framework switch for its own sake, a sidebar on desktop
(four places fit in a header), or charts that need a charting library.

## Design

The mockups are on a Claude Design canvas: *detectkit web redesign*. Each
artboard has a light/dark switch, and all of them use synthetic metrics.

### Who comes, and why

The design starts from what a person is trying to do. The pages follow from that.

| They arrive | Their question | Where they land |
|---|---|---|
| From an alert link in chat | Is this real, how bad is it, what else broke, is it still going? | One incident |
| For a morning look | Is anything wrong? Is some metric noisy? | Overview |
| Because a metric alerts too often or too late | What would better settings have done? | Metric page, Tune |
| To set up a new metric's neighbours | Will its alerts be grouped with the right metrics? | Relations |
| Because something changed | Who changed it, and did the last run fail? | Activity |

Two rules come from this table:
- **A page answers its question top to bottom, in one column.** There are no side
  panels to cross-read. The first mockup split an incident into two columns, a
  bar timeline and a second table, and readers could not tell how the parts
  related. That is the failure this rule prevents.
- **Every block says how it relates to the one before.** Sections are numbered
  and titled as answers ("What it looks like", "What happened, in order"). A line
  under each title says what it shows.

### Information architecture

| Place | Route | Answers | Replaces |
|---|---|---|---|
| **Overview** | `/` | Is anything broken right now? How did each metric behave? | Metrics tab + tiles |
| **Incidents** | `/incidents`, `/incidents/<id>` | What broke, which metrics broke together, and what was sent about it? | Events + Groups |
| **Relations** | `/relations` | Which metrics belong together, and why does that matter? | Families |
| **Activity** | `/activity` | What ran, and who changed what? | Audit + the jobs drawer history |
| **Metric page** | `/m/<name>` (tabs `?tab=`) | Everything about one metric | iframe overlay + `/tune/<p>/<m>` + Builder edit |

Rules:

- Every place opens with an `<h1>` and **one sentence of purpose**. The sentences
  are in the mockups. For example, Relations: "Which metrics belong together. When
  related metrics break at the same time, they become one incident and one alert
  instead of several."
- **Words.** An *incident* is the user-facing name for an anomaly event. Its
  *Sent* section lists the alert messages, with a grouped message marked as one.
  The API and MCP keep their names (`/api/events`, `list_events`,
  `/api/alert-groups`). Only UI labels change, so no contract moves.
- **The incident list** is one table grouped by day. Its columns are status,
  what broke, start, duration and what was sent. "What broke" is a title plus
  each member with its deviation. Blips that sent no alert are hidden behind one
  checkbox that shows their count. This follows the v0.93.2 episode rule: any
  enabled block's quorum holds.
- **One incident** is one column with a summary and three numbered sections:
  - A title, a status chip and **one sentence**: "Two slices of one measure
    dropped below their expected range 10 minutes apart. One alert went out for
    both. It is still going."
  - Then four facts: started, lasting, metrics, messages sent.
  - **1 · How far each metric fell.** One chart with every member as a line.
    It plots the gap from that metric's own expected value (0% = as expected), on
    a shared time axis, with the incident span shaded and the alert marker on top.
    Each line is labeled at its end ("eu −37%"). A legend under the chart gives
    each metric's role ("region = eu · broke first"). One line below says why
    they are together. Metrics with different scales stay comparable, and a reader
    sees at once that there are N metrics and who broke first. The first draft
    used one chart per member, and it left readers asking why there were two.
    Each metric's real values and band are one click away, on its page.
  - **2 · What happened, in order.** A log with one line per step and a second
    line that says *why*:
    - "fell below its expected range". Why: which detectors flagged it.
    - "joined this incident". Why: the relation, such as "another slice of
      sessions_started".
    - "one alert sent to …". Why: the quorum, and that grouping made it one
      message.
    - "still below, no new message". Why: no repeat while open, and a recovery
      will be sent.

    The *Sent* data (alert groups) appears here as steps, not as a second table.
  - **3 · Unusual at the same time, but not part of it.** The `also_anomalous`
    neighbours, each with the reason it stays separate and a link to its own
    incident.
- **Relations is tabs, one per kind of connection**: Families · Same table ·
  Broke together · Not connected, each with its count. Nothing is a long scroll.
  - Under the tabs, one line states the selected kind's source and its effects,
    as Yes/No chips:
    - Families come from `lineage`. They give one incident, and with
      `alert_grouping` one alert message. They are shown as related.
    - Same table comes from the SQL. It gives one incident only.
    - Broke together comes from `dtk correlate`. It is shown as related, and
      joins incidents only under `correlation.learned_links`.

    The chips read from the project config, so they say what *this* project
    does.
  - **Families** is master–detail: a list of families on the left, each with
    its count of slices, whether it is alerting, and "1 found, not declared". The
    selected family is on the right as a tree: total → slices with their filter →
    ratios, each with its live status.
  - **Suggestions sit where they would land.** "Look for undeclared slices" (the
    30-day "looks derived" check) is a button on the tab bar. A finding appears
    as a dashed row inside the family it would join, with *Add to this family*
    (a config proposal) and *Not related*.
  - **Same table** lists each table with the metrics that read it. One quiet line
    names the shared dimension tables that are ignored.
  - **Broke together** reads as a sentence per row: "When room_joins breaks →
    round_completed breaks too, in 6 of 8 incidents, 4× chance".
  - **Not connected** shows the metrics as links, with how to connect one.
- **Overview shows how each metric is watched, on demand.** The table gets a
  short "Watched by" column (`mad + bounds`, `mad · by weekday`, `zscore ·
  trend`). A chevron at the row start opens the row in place: four plain
  sentences, each with the config keys under it in mono, for people who know
  them:
  - **Expected value**, for example "The median of the same hour over the last
    30 days, ± 3 typical deviations";
  - **Hard limits**;
  - **Alerts when**, for example "both agree, for 2 points in a row, only on
    drops";
  - **Data and delivery**: interval, delay, channels and cooldown.

  The open row has *Tune it* and *All settings*. The sentences come from one
  describer per detector type and one for the alert block, shared with the
  metric page header. There is no second source of truth.
- **The metric page has tabs** Chart · Tune · Settings · Incidents · History.
  - *Chart* is the report renderer mounted in the page, not in an iframe.
  - *Tune* is the tune cockpit mounted the same way. It writes back exactly as
    today.
  - *Settings* is the Builder form with the YAML a click away.
  - *History* lists runs, autotune results and `metrics/.history` versions.
  - The URL is the share link: an alert's `web_url` lands here.
- **Run now** stays in the header as a sheet, not a drawer. Running jobs show at
  the top of Activity.

### The time range

Four fixed pills (24h / 7d / 30d / 90d) don't fit real work. One control replaces
them on Overview, Incidents, Activity and the metric page:
- **The button says the range in words and dates**, for example "Last 7 days ·
  4 Dec 15:00 → now". Beside it:
  - ‹ › move the range by its own length;
  - *Zoom out* doubles it;
  - a *Live* mark shows when the range ends now, and the page then refreshes
    every minute.
- **The popover:**
  - quick ranges (1h, 6h, 24h, 3d, 7d, 30d, 90d, today, yesterday);
  - a context row: "Around the open incident";
  - a single text field that takes `12h`, `3d`, `2w`, `yesterday` or `8 Dec
    14:00 – 18:00`;
  - from/to fields that take `now − 7d` or a date;
  - the three most recent ranges.
- **The range is in the URL** (`?from=&to=`), so a shared link opens the same
  view.
- **An alert's `web_url` opens around the alert**: the metric page, from a few
  hours before the alert to now, sized by the metric's interval.
- **The chart and the control are one state.** Zooming or panning a chart, or
  moving the navigator window, updates the range and the URL. Choosing a range
  moves the chart. On the metric page the loaded history is wider than the
  range, so panning past it needs no reload until the edge.

### What the metric page keeps

The report and tune charts already have controls tuned over many sessions. The
redesign mounts them as they are and changes none of them:
- **Navigation:**
  - wheel zoom anchored at the cursor;
  - drag to pan;
  - the navigator strip with the whole series, where the window can be dragged
    and resized from either edge and the wheel over the strip centres the zoom;
  - double-click to reset;
  - the hover readout.
- **Labeling in Tune:**
  - drag to mark an incident; drag its edges to resize it;
  - Delete / Backspace removes the selected one;
  - the lasso around anomaly dots;
  - the threshold capture tool (direction, value, gap and capture window);
  - Esc leaves the active tool.
- **The tune workflow:**
  - the live preview of alerts under the new settings;
  - autotune from the cockpit;
  - write-back to the metric YAML with the `.history` archive.

The only change is that the chart's view is now the page's time range.

### What the metric editor keeps

The Builder (`metric-form`, the SQL editor, the YAML view, OSI import, the
validate → archive → write path) is not redesigned. Its layout and behaviour
were tuned over many sessions. It moves as it is:
- into the metric page's **Settings** tab, for editing;
- behind **New metric** on Overview, for creating.

It takes on the shared tokens and the light/dark theme. Any later change to it
gets its own review. It is not part of this RFC.

### Visual direction

- **Tokens.** There is one source, `website/src/styles/tokens.css` (derived from
  `brand.css`). Its `:root` holds the light values and `[data-theme=dark]` the
  dark ones. The report, tune and UI bundles inline that one file, and the HTML
  shells stop copying tokens. Charts read colours from CSS variables at draw time
  and redraw when the theme changes.
- **Palette.** It stays on brand: the paper light theme, a warm near-black dark
  theme (not the terminal blue-black), and clay as the only accent.
  - The accent is used for buttons, the current tab and the alert marker, and
    nothing else.
  - The status colours keep their meaning (`--st-anomaly` etc.), always paired
    with a word ("Alerting · 40 min").
  - Every text pair passes 4.5:1. The dark-theme accent is a lighter clay for
    text on dark grounds.
- **Type.** Schibsted Grotesk for UI and JetBrains Mono for metric names and
  numbers, as `design.md` already says. Metric names are always mono, so they read
  as identifiers.
- **Layout.**
  - Rows are separated by hairlines, and cards hold groups.
  - Content is `max-width: 1280px`.
  - Wide tables scroll in their own box.
  - Below 720 px the header nav becomes a bottom dock (Overview · Incidents ·
    Relations · Activity, icon + word). Filters go behind one "Filters" button.
- **The theme toggle** sits in the header. It cycles system → light → dark,
  keeps the choice in `localStorage` (`dtk-theme`) and sets `data-theme` before
  first paint, so there is no flash.

### PWA

`dtk ui` and `dtk serve /ui/<project>` serve:
- `manifest.webmanifest`: name, `display: standalone`, `start_url` = the
  project's UI root, and theme colours for both themes;
- 192/512 icons from the bot icon geometry;
- `<meta name="theme-color">` per theme.

There is **no service worker**. The dashboard shows live state, and an offline
copy would mislead. Installing only gives an icon and a window without browser
chrome.

### Compatibility

- The pipeline and its contracts don't change: no config fields, no
  `detector_id`, no tables, no alert bytes. This is a UI-only RFC.
- Old routes redirect: `/tune/<p>/<m>` → `/m/<m>?tab=tune`. Old hash views
  (`#events`, `#groups`, `#families`, `#audit`) map to the new places.
- `dtk run --report` keeps producing one self-contained HTML file. It picks up the
  shared tokens and the toggle.
- `dtk serve` read-only mode hides every write control, as today. The reader view
  in the mockups is the same layout without *Run now*, *Save* or *Declare*.

## Alternatives considered

- **Restyle only and keep the five tabs.** This fixes #226 but leaves a reader
  unable to tell Events from Groups. Rejected: naming was the bigger complaint.
- **Move to React/Preact.** The bundles are vanilla TS and committed, so a
  framework would add weight and a build step to every `report.html`. The IA
  change doesn't need one. This could be revisited if the metric page's tab state
  gets hard to manage.
- **A desktop sidebar.** Four places fit in the header, and a sidebar costs
  240 px on every page.
- **A service worker for offline use.** Rejected for the reason above.

## Open questions

1. Should *Overview* keep the tile strip, or only the "Right now" sentence and
   the table? The mockup keeps three small tiles.
2. Should *Relations* get a graph view later, or are lists enough for projects
   with fewer than about 100 metrics?
3. Is *Incidents* the right word for low-severity episodes, or should it be
   *Problems*? It is a UI string, so it is cheap to change before phase 2 ships.
4. Should the report HTML default to the system theme or keep light for printing?

## Phases

Each phase is a separate PR and release. The bundles are regenerated, and the
`website` CI job keeps them honest.

- [x] Phase 1 — **one token source + the theme toggle** (closes #226) ✅ 2026-12-11, v0.95.0. Covers the
  report, tune and UI bundles; charts read the tokens; `design.md` is updated.
- [x] Phase 2 — **the four places**, in three PRs:
  - [x] 2a — Overview, Incidents (Events + Groups merged; a row opens in place into
    the three numbered sections), Relations (rebuilt Families, as tabs with the
    effect chips; a finding sits in its family), Activity (Audit + job history); a
    purpose sentence on each, URL-held state and the old view names mapped. ✅
    2026-12-11, v0.96.0. The place is held in `?view=` rather than a path route:
    `dtk ui` and `dtk serve` serve one page per project, and path routes arrive with
    the metric page in phase 3, which needs server routes anyway.
  - [x] 2b — the time range control, shared by every place (`?from=&to=`, the
    popover, the chart and the control as one state). ✅ 2026-12-11, v0.97.0. Every
    `window` argument takes one grammar (`control/time_range.py`: `all`, a duration,
    or `<from>..<to|now>`), so a range in the past is respected at its end. The
    chart half of "one state" (dragging the chart moves the control) waits for the
    metric page in phase 3, where the chart and the control share a page.
  - [x] 2c — the incident page with the "how far each metric fell" chart, the
    Overview "Watched by" column and its describer, and *Add to this family*. ✅
    2026-12-11, v0.99.0 (shipped with phases 3 and 4 in one release). The page is
    `?incident=<id>`, not a path, for the reason in 2a. *Add to this family* opens the
    neighbour's Settings with `lineage: measure:` prefilled; on `dtk serve` the save is
    the editor's usual proposal.
- [x] Phase 3 — **the metric page** ✅ 2026-12-11, v0.99.0. `?metric=<name>&tab=…`
  (alert `web_url` links already point at `/ui/<project>?metric=<name>`). The report
  and tune renderers are mounted in the page (no iframe); Settings = the Builder
  inline; History = archived versions, labels, autotune runs. `/tune/{p}/{m}` 307s to
  the Tune tab (`?payload=1` = the JSON). Zooming the chart moves the range control,
  which closes 2b's "one state".
- [x] Phase 4 — **phone + PWA** ✅ 2026-12-11, v0.99.0: the bottom dock, card rows,
  44 px targets, safe areas, the manifest and icons, and `theme-color`. The filters
  sheet became one horizontally scrolling tag row: the only filter is the tag, and a
  sheet for one control was heavier than the row.

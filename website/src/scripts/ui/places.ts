// The four places of `dtk ui` (RFC 0004 phase 2) and the sentence each one opens with.
//
// Every place answers one question, so it opens with an <h1> and one sentence of
// purpose. The place lives in `?view=`; the names of the five old views still open
// the place that replaced them, so old links keep working.

export type Place = 'overview' | 'incidents' | 'relations' | 'activity';
export const PLACES: readonly Place[] = ['overview', 'incidents', 'relations', 'activity'];

const HEADINGS: Record<Place, { label: string; purpose: string }> = {
  overview: {
    label: 'Overview',
    purpose: 'Is anything broken right now, and how did each metric behave over this range?',
  },
  incidents: {
    label: 'Incidents',
    purpose: 'What broke, which metrics broke together, and what was sent about it.',
  },
  relations: {
    label: 'Relations',
    purpose:
      'Which metrics belong together. When related metrics break at the same time, they become ' +
      'one incident and one alert instead of several.',
  },
  activity: {
    label: 'Activity',
    purpose: 'What ran from here, and who changed what.',
  },
};

/** The old view names (before RFC 0004) and the place that replaced each. */
const LEGACY: Record<string, Place> = {
  metrics: 'overview',
  events: 'incidents',
  groups: 'incidents',
  families: 'relations',
  audit: 'activity',
};

export function placeHeading(place: Place): { label: string; purpose: string } {
  return HEADINGS[place];
}

/** The place a `?view=` value opens: a current name, an old one, or Overview. */
export function placeFromQuery(value: string | null, available: readonly Place[]): Place {
  if (!value) return 'overview';
  const place = (PLACES as readonly string[]).includes(value) ? (value as Place) : LEGACY[value];
  return place && available.includes(place) ? place : 'overview';
}

/** The <h1> and the purpose sentence a place opens with. */
export function buildPlaceHeading(place: Place): HTMLElement {
  const head = document.createElement('div');
  head.className = 'dtk-place-head';
  const h1 = document.createElement('h1');
  h1.className = 'dtk-place-h1';
  h1.textContent = HEADINGS[place].label;
  const p = document.createElement('p');
  p.className = 'dtk-place-purpose';
  p.textContent = HEADINGS[place].purpose;
  head.append(h1, p);
  return head;
}

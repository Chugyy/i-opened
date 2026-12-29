/** Fuseau de l'appareil du visiteur : fiable sans demander sa position. */
export function deviceTimezone(fallback: string): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || fallback;
}

/** Jour civil `AAAA-MM-JJ` d'un instant, vu depuis ce fuseau. */
export function dayIn(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(iso));
}

export function timeIn(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('fr-FR', { timeZone, hour: '2-digit', minute: '2-digit' }).format(new Date(iso));
}

export function longDayIn(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat('fr-FR', { timeZone, weekday: 'long', day: 'numeric', month: 'long' }).format(new Date(iso));
}

function utcOffset(timeZone: string, at: Date): string {
  const name = new Intl.DateTimeFormat('en-US', { timeZone, timeZoneName: 'shortOffset' })
    .formatToParts(at).find((p) => p.type === 'timeZoneName')?.value ?? 'GMT';
  return name.replace('GMT', 'UTC');
}

// Noms français des fuseaux les plus probables ; les autres gardent leur nom de ville.
const FRENCH_NAMES: Record<string, string> = {
  'Indian/Reunion': 'La Réunion',
  'Indian/Mauritius': 'Maurice',
  'Indian/Mayotte': 'Mayotte',
  'Europe/Paris': 'Paris',
  'Europe/Brussels': 'Bruxelles',
  'Europe/Zurich': 'Zurich',
  'Europe/London': 'Londres',
  'America/Toronto': 'Montréal',
  'America/Guadeloupe': 'Guadeloupe',
  'America/Martinique': 'Martinique',
  'America/Cayenne': 'Guyane',
  'Pacific/Noumea': 'Nouméa',
  'Pacific/Tahiti': 'Tahiti',
};

export function placeName(timeZone: string): string {
  return FRENCH_NAMES[timeZone] ?? (timeZone.split('/').pop() ?? timeZone).replaceAll('_', ' ');
}

/** « La Réunion (UTC+4) » */
export function timezoneLabel(timeZone: string, at: Date = new Date()): string {
  return `${placeName(timeZone)} (${utcOffset(timeZone, at)})`;
}

export function allTimezones(current: string): string[] {
  return [...new Set([current, ...Object.keys(FRENCH_NAMES), ...Intl.supportedValuesOf('timeZone')])]
    .sort((a, b) => placeName(a).localeCompare(placeName(b), 'fr'));
}

// Rough, human phrasing for context; precision is deliberately omitted.
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function span(ms: number): string {
  if (ms < 2 * MINUTE) return "a minute";
  if (ms < HOUR) return `${Math.round(ms / MINUTE / 5) * 5 || 5} minutes`;
  if (ms < DAY) return `about ${Math.round(ms / HOUR)} hours`;
  return `about ${Math.round(ms / DAY)} days`;
}

export function agoPhrase(iso: string, now: Date): string {
  return `${span(Math.max(0, now.getTime() - Date.parse(iso)))} ago`;
}

export function aheadPhrase(iso: string, now: Date): string {
  return `in ${span(Math.max(0, Date.parse(iso) - now.getTime()))}`;
}

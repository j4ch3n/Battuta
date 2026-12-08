// Zero-dependency owner-timezone handling built on Intl (no Temporal).
export const DEFAULT_OWNER_TIMEZONE = "Europe/London";

export const TIMEZONE_LABELS: readonly { label: string; zone: string }[] = [
  { label: "Beijing", zone: "Asia/Shanghai" },
  { label: "Paris", zone: "Europe/Paris" },
  { label: "London", zone: "Europe/London" },
  { label: "Turkey", zone: "Europe/Istanbul" },
  { label: "San Francisco", zone: "America/Los_Angeles" },
  { label: "New York", zone: "America/New_York" },
  { label: "Japan", zone: "Asia/Tokyo" },
];

const MAX_SUGGESTION_DISTANCE = 3;
const MAX_SUGGESTIONS = 3;

function levenshtein(a: string, b: string): number {
  let previous = Array.from({ length: b.length + 1 }, (_, index) => index);
  for (let i = 1; i <= a.length; i++) {
    const current = [i];
    for (let j = 1; j <= b.length; j++) {
      current[j] = Math.min(
        previous[j] + 1,
        current[j - 1] + 1,
        previous[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1),
      );
    }
    previous = current;
  }
  return previous[b.length];
}

// Resolves a label or IANA name, or throws a message the model can act on.
export function resolveTimezone(input: string): string {
  const value = input.trim();
  const label = TIMEZONE_LABELS.find((item) => item.label.toLowerCase() === value.toLowerCase());
  if (label) return label.zone;
  const zones = Intl.supportedValuesOf("timeZone");
  if (zones.includes(value)) return value;

  const needle = value.toLowerCase();
  const suggestions = zones
    .map((zone) => {
      const city = (zone.split("/").pop() ?? zone).replace(/_/g, " ").toLowerCase();
      const distance = Math.min(levenshtein(needle, city), levenshtein(needle, zone.toLowerCase()));
      return { zone, distance };
    })
    .filter((item) => item.distance <= MAX_SUGGESTION_DISTANCE)
    .sort((a, b) => a.distance - b.distance)
    .slice(0, MAX_SUGGESTIONS)
    .map((item) => item.zone);

  const hint = suggestions.length ? ` Did you mean: ${suggestions.join(", ")}?` : "";
  const labels = TIMEZONE_LABELS.map((item) => item.label).join(", ");
  throw new Error(`Unknown timezone '${value}'.${hint} Use one of ${labels}, or an IANA name.`);
}

const FORMAT_FIELDS: Intl.DateTimeFormatOptions = {
  year: "numeric",
  month: "numeric",
  day: "numeric",
  hour: "numeric",
  minute: "numeric",
  second: "numeric",
  hourCycle: "h23",
};

// Wall-clock reading of `epochMs` in `zone`, expressed as UTC milliseconds.
function wallClockMs(epochMs: number, zone: string): number {
  const fields = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { ...FORMAT_FIELDS, timeZone: zone })
      .formatToParts(epochMs)
      .map((part) => [part.type, part.value]),
  );
  return Date.UTC(
    Number(fields.year),
    Number(fields.month) - 1,
    Number(fields.day),
    Number(fields.hour),
    Number(fields.minute),
    Number(fields.second),
  );
}

// Adds calendar days in `zone`, keeping the local wall-clock time across DST changes.
export function addCalendarDays(instant: string, zone: string, days: number): string {
  const start = Math.floor(Date.parse(instant) / 1000) * 1000;
  const target = wallClockMs(start, zone) + days * 86_400_000;
  let guess = target - (wallClockMs(start, zone) - start);
  for (let i = 0; i < 2; i++) guess = target - (wallClockMs(guess, zone) - guess);
  return new Date(guess).toISOString();
}

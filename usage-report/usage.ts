import { execFile } from "node:child_process";
import { tmpdir } from "node:os";

/** Runs a CLI and resolves its stdout; rejects with a short, credential-free reason. */
export type Run = (command: string, args: string[]) => Promise<string>;

type Reset = { kind: "at"; ms: number } | { kind: "unused" } | { kind: "raw"; text: string };
interface Limit {
  label: string;
  usedPercent: number;
  reset?: Reset;
}
interface Group {
  title: string;
  limits: Limit[];
}
type Report = { groups: Group[] } | { title: string; error: string };

const TIMEOUT_MS = 60_000;
const MINUTE = 60_000;
// Resets are at most a week out; the grace covers a reset that passed while the CLI was printing.
const FUTURE_LIMIT_MS = 8 * 24 * 60 * MINUTE;
const PAST_GRACE_MS = 60 * MINUTE;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
// 2.1.346 adds a pace segment ('2h 10m of 5h', 'day 3 of 7') between '% used' and '· resets'.
const CLAUDE_LINE = /^(Current [^:]+): (\d{1,3})% used(?: · (?!resets )[^·]+)*(?: · resets (.+))?$/;
// Observed forms: "Nov 29, 10:09pm (UTC)" (2.1.332), "Nov 29 at 10:09pm (Europe/London)" (2.1.326);
// both drop ":00" on the hour ("Dec 2, 4am (UTC)").
const CLAUDE_RESET =
  /^([A-Z][a-z]{2}) (\d{1,2})(?:,| at) (\d{1,2})(?::(\d{2}))?(am|pm) \(([^()\s]+)\)$/;
const AGY_WINDOWS: Record<string, string> = { "5h": "5-hour", weekly: "Weekly" };
const UTC_FORMAT = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  weekday: "short",
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function reportsError(stdout: string): boolean {
  try {
    return record(JSON.parse(stdout))?.status === "ERROR";
  } catch {
    return false;
  }
}

export const runCli = (command: string, args: string[], timeoutMs = TIMEOUT_MS): Promise<string> =>
  new Promise((resolve, reject) => {
    execFile(
      command,
      args,
      { cwd: tmpdir(), timeout: timeoutMs, maxBuffer: 1024 * 1024 },
      (error, stdout) => {
        if (!error) return resolve(stdout);
        // A CLI that exits on its own can still say why on stdout; only the fact is shown, not the text.
        if (!error.killed && reportsError(stdout))
          return reject(new Error(`${command} reported an error; check its sign-in`));
        // Never forward stderr or stdout: they are not ours to show and may carry account details.
        const code = (error as NodeJS.ErrnoException).code;
        if (code === "ENOENT")
          return reject(new Error(`${command} is not installed or not on PATH`));
        if (error.killed) return reject(new Error(`${command} timed out`));
        reject(new Error(`${command} exited with an error`));
      },
    );
  });

/** Wall time in the printed zone → UTC epoch ms, choosing the year that puts it in the reset horizon. */
export function parseClaudeReset(text: string, now: Date): Reset {
  const match = CLAUDE_RESET.exec(text);
  const month = match ? MONTHS.indexOf(match[1]) + 1 : 0;
  const hour12 = match ? Number(match[3]) : 0;
  if (!match || month === 0 || hour12 < 1 || hour12 > 12) return { kind: "raw", text };
  const hour = (hour12 % 12) + (match[5] === "pm" ? 12 : 0);
  const year = now.getUTCFullYear();
  for (const candidate of [year, year + 1, year - 1]) {
    try {
      const ms = Temporal.PlainDateTime.from(
        { year: candidate, month, day: Number(match[2]), hour, minute: Number(match[4] ?? "0") },
        { overflow: "reject" },
      ).toZonedDateTime(match[6], { disambiguation: "reject" }).epochMilliseconds;
      const ahead = ms - now.getTime();
      if (ahead >= -PAST_GRACE_MS && ahead <= FUTURE_LIMIT_MS) return { kind: "at", ms };
    } catch {
      // Invalid day for this year, unknown zone, or a wall time skipped by a DST change.
      continue;
    }
  }
  return { kind: "raw", text };
}

function record(value: unknown): Record<string, unknown> | undefined {
  return typeof value === "object" && value !== null
    ? (value as Record<string, unknown>)
    : undefined;
}

export function parseClaude(stdout: string, now: Date): Report {
  const title = "Claude Code";
  let result: Record<string, unknown> | undefined;
  try {
    result = record(JSON.parse(stdout));
  } catch {
    return { title, error: "unexpected output from claude" };
  }
  if (!result || result.is_error === true || typeof result.result !== "string")
    return { title, error: "claude did not return usage" };
  const limits = result.result
    .split("\n")
    .map((line) => CLAUDE_LINE.exec(line.trim()))
    .filter((match) => match !== null)
    .map((match) => ({
      label: match[1],
      usedPercent: Number(match[2]),
      reset: match[3] === undefined ? undefined : parseClaudeReset(match[3], now),
    }));
  if (!limits.length) return { title, error: "usage lines not recognised in claude output" };
  return { groups: [{ title, limits }] };
}

export function parseAgy(stdout: string): Report {
  const title = "Antigravity";
  let groups: unknown;
  try {
    groups = record(record(record(JSON.parse(stdout))?.command)?.data)?.groups;
  } catch {
    return { title, error: "unexpected output from agy" };
  }
  if (!Array.isArray(groups) || !groups.length) return { title, error: "agy did not return quota" };
  const parsed: Group[] = [];
  for (const raw of groups) {
    const group = record(raw);
    if (typeof group?.name !== "string" || !Array.isArray(group.buckets))
      return { title, error: "unrecognised agy quota group" };
    const limits: Limit[] = [];
    for (const rawBucket of group.buckets) {
      const bucket = record(rawBucket);
      const fraction = bucket?.remaining_fraction;
      if (typeof fraction !== "number" || !(fraction >= 0 && fraction <= 1))
        return { title, error: "unrecognised agy quota bucket" };
      const window = typeof bucket?.window === "string" ? bucket.window : "";
      const label =
        AGY_WINDOWS[window] ?? (typeof bucket?.name === "string" ? bucket.name : window);
      limits.push({
        label,
        usedPercent: Math.round((1 - fraction) * 100),
        reset: agyReset(bucket?.reset_time),
      });
    }
    parsed.push({ title: `${title} · ${group.name}`, limits });
  }
  return { groups: parsed };
}

function agyReset(value: unknown): Reset | undefined {
  if (typeof value !== "string") return undefined;
  try {
    const ms = Temporal.Instant.from(value).epochMilliseconds;
    // agy reports the Unix epoch for a group with no consumption yet.
    return ms === 0 ? { kind: "unused" } : { kind: "at", ms };
  } catch {
    return { kind: "raw", text: value };
  }
}

function escape(text: string): string {
  return text.replace(/[\\`*_[\]~|<>#]/g, "\\$&");
}

export function formatUtc(ms: number): string {
  return `${UTC_FORMAT.format(new Date(ms))} UTC`;
}

export function countdown(ms: number, now: Date): string {
  const minutes = Math.floor((ms - now.getTime()) / MINUTE);
  if (minutes <= 0) return "due now";
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  if (days) return `in ${days}d ${hours}h`;
  return hours ? `in ${hours}h ${minutes % 60}m` : `in ${minutes}m`;
}

function bar(percent: number): string {
  const filled = Math.min(10, Math.max(0, Math.round(percent / 10)));
  return "▰".repeat(filled) + "▱".repeat(10 - filled);
}

function resetText(reset: Reset | undefined, now: Date): string {
  if (!reset) return "";
  if (reset.kind === "unused") return " · not used yet";
  if (reset.kind === "raw") return ` · resets ${escape(reset.text)} (time not recognised)`;
  return ` · resets ${formatUtc(reset.ms)} (${countdown(reset.ms, now)})`;
}

export function renderReports(reports: Report[], now: Date): string {
  const sections = reports.flatMap((report) =>
    "error" in report
      ? [`**${report.title}**\n- ⚠️ Unavailable: ${escape(report.error)}`]
      : report.groups.map(
          (group) =>
            `**${escape(group.title)}**\n` +
            group.limits
              .map(
                (limit) =>
                  `- ${escape(limit.label)}: ${bar(limit.usedPercent)} **${limit.usedPercent}%** used` +
                  resetText(limit.reset, now),
              )
              .join("\n"),
        ),
  );
  return [`📊 **Usage** · ${formatUtc(now.getTime())}`, ...sections].join("\n\n");
}

async function report(
  title: string,
  read: () => Promise<string>,
  parse: (stdout: string) => Report,
): Promise<Report> {
  try {
    return parse(await read());
  } catch (error) {
    return { title, error: error instanceof Error ? error.message : "unavailable" };
  }
}

/** Markdown summary of every quota group; one provider failing never hides the other. */
export async function usageSummary(run: Run, now: () => Date): Promise<string> {
  const reports = await Promise.all([
    report(
      "Claude Code",
      () => run("claude", ["-p", "/usage", "--output-format", "json"]),
      (stdout) => parseClaude(stdout, now()),
    ),
    report("Antigravity", () => run("agy", ["-p", "/quota", "--output-format", "json"]), parseAgy),
  ]);
  return renderReports(reports, now());
}

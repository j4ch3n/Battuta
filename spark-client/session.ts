import { credentialRules, redact } from "@visulima/redact";

export interface SparkTurn {
  cursor: string;
  role: "owner" | "assistant";
  text: string;
  timestamp: string | null;
}

// Rough budget for the conversation sent to the Decision API and triage (about 3k tokens at 4 characters per token).
export const SNAPSHOT_CHAR_BUDGET = 12_000;
// Earlier text repeated ahead of a backlog chunk; at least the preceding turn is always repeated.
const SNAPSHOT_OVERLAP_CHARS = 2_000;
// With no acknowledged cursor yet, only chat this recent is read, so older history is never replayed.
export const FIRST_RUN_LOOKBACK_MS = 24 * 60 * 60_000;

export interface SparkSnapshot {
  turns: SparkTurn[];
  unprocessedOwnerCursors: string[];
  droppedTurns: number;
  lastOwnerCursor: string | null;
  lastOwnerTime: string | null;
  idleMinutes: number | null;
  hasUnprocessed: boolean;
}

const object = (value: unknown): Record<string, unknown> =>
  value && typeof value === "object" ? (value as Record<string, unknown>) : {};

// Picks the contiguous turns to expose: the newest that fit the budget, unless that would cut unprocessed
// owner turns. Then it is the oldest pending chunk, and acknowledging it brings up the next one.
function chunkRange(turns: readonly SparkTurn[], fresh: readonly SparkTurn[]): [number, number] {
  let from = turns.length;
  let used = 0;
  while (from > 0 && used + turns[from - 1].text.length <= SNAPSHOT_CHAR_BUDGET)
    used += turns[--from].text.length;
  const first = fresh.length ? turns.indexOf(fresh[0]) : turns.length;
  if (from <= first) return [from, turns.length];
  let start = first;
  used = 0;
  while (
    start > 0 &&
    (start === first || used + turns[start - 1].text.length <= SNAPSHOT_OVERLAP_CHARS)
  )
    used += turns[--start].text.length;
  // Turns are capped at 4000 characters, so the overlap and the first unprocessed turn always fit.
  const unprocessed = new Set(fresh);
  let end = first + 1;
  used += turns[first].text.length;
  for (let i = first + 1; i < turns.length; i++) {
    used += turns[i].text.length;
    if (used > SNAPSHOT_CHAR_BUDGET) break;
    if (unprocessed.has(turns[i])) end = i + 1;
  }
  return [start, end];
}

function visible(text: string): string {
  let result = "";
  let offset = 0;
  while (offset < text.length) {
    const start = text.indexOf("<!--", offset);
    if (start === -1) {
      result += text.slice(offset);
      break;
    }
    const close = text.indexOf("-->", start + 4);
    const lineStart = text.lastIndexOf("\n", start - 1) + 1;
    const after = close === -1 ? text.length : close + 3;
    const newline = text.indexOf("\n", after);
    const lineEnd = newline === -1 ? text.length : newline;
    const ownsLine =
      /^[ \t]*(?:(?:>[ \t]*)+)?(?:(?:[-+*]|\d+[.)])[ \t]+)?$/u.test(text.slice(lineStart, start)) &&
      text.slice(after, lineEnd).trim() === "";
    result += text.slice(offset, ownsLine ? lineStart : start);
    if (close === -1) break;
    offset = ownsLine ? (newline === -1 ? text.length : newline + 1) : after;
  }
  return result.replace(/<(?:!-?)?$/u, "").trim();
}

export function collectSparkSnapshot(
  entries: readonly unknown[],
  ackCursor: string | null,
  now: number,
): SparkSnapshot {
  const turns: SparkTurn[] = [];
  const ackIndex =
    ackCursor === null ? -1 : entries.findIndex((item) => object(item).id === ackCursor);
  const fresh: SparkTurn[] = [];
  let last: { cursor: string; timestamp: string | null } | undefined;
  for (const [index, item] of entries.entries()) {
    const entry = object(item);
    const message = object(entry.message);
    if (
      entry.type !== "message" ||
      typeof entry.id !== "string" ||
      entry.id.length > 256 ||
      (message.role !== "user" && message.role !== "assistant") ||
      message.stopReason === "error" ||
      message.stopReason === "aborted"
    )
      continue;
    let text =
      typeof message.content === "string"
        ? message.content
        : Array.isArray(message.content)
          ? message.content
              .map(object)
              .filter((part) => part.type === "text" && typeof part.text === "string")
              .map((part) => part.text)
              .join("\n")
          : "";
    const lines = text.split("\n");
    const kept: string[] = [];
    for (let i = 0; i < lines.length; i++) {
      if (/^\[attachments(?:\|[^\]]*)?\](?: .+)?$/.test(lines[i])) {
        while (lines[i + 1]?.startsWith("- ")) i++;
      } else if (
        !lines[i].startsWith("[voice message could not be transcribed:") &&
        !/^\[voice\](?: .*)?$/.test(lines[i])
      )
        kept.push(lines[i]);
    }
    text = kept.join("\n");
    if (message.role === "assistant") text = visible(text);
    text = redact(text.trim(), credentialRules);
    let timestamp: string | null =
      typeof entry.timestamp === "string" &&
      entry.timestamp.length <= 64 &&
      /(?:Z|[+-]\d\d:\d\d)$/.test(entry.timestamp) &&
      Number.isFinite(Date.parse(entry.timestamp))
        ? entry.timestamp
        : null;
    if (
      !timestamp &&
      typeof message.timestamp === "number" &&
      Number.isFinite(message.timestamp) &&
      Number.isFinite(new Date(message.timestamp).getTime())
    )
      timestamp = new Date(message.timestamp).toISOString();
    if (message.role === "user") last = { cursor: entry.id, timestamp };
    if (!text) continue;
    // Untimed messages count as recent.
    if (ackCursor === null && timestamp && now - Date.parse(timestamp) > FIRST_RUN_LOOKBACK_MS)
      continue;
    const turn: SparkTurn = {
      cursor: entry.id,
      role: message.role === "user" ? "owner" : "assistant",
      text: text.slice(0, 4000),
      timestamp,
    };
    turns.push(turn);
    if ((ackCursor === null || ackIndex >= 0) && index > ackIndex && turn.role === "owner")
      fresh.push(turn);
  }
  const boundedTurns = turns.slice(...chunkRange(turns, fresh));
  const kept = new Set(boundedTurns);
  const chunk = fresh.filter((turn) => kept.has(turn));
  // While chunks remain, the owner cursor to acknowledge is the end of this one, not the latest message.
  const observed = chunk.length < fresh.length ? chunk[chunk.length - 1].cursor : last?.cursor;
  return {
    turns: boundedTurns,
    unprocessedOwnerCursors: chunk.map((turn) => turn.cursor),
    droppedTurns: turns.length - boundedTurns.length,
    lastOwnerCursor: observed ?? null,
    lastOwnerTime: last?.timestamp ?? null,
    idleMinutes: last?.timestamp ? Math.max(0, (now - Date.parse(last.timestamp)) / 60_000) : null,
    hasUnprocessed: !!last && last.cursor !== ackCursor,
  };
}

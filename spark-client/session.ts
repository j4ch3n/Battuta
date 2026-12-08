import { credentialRules, redact } from "@visulima/redact";

export interface SparkTurn {
  cursor: string;
  role: "owner" | "assistant";
  text: string;
  timestamp: string | null;
}

// Rough budget for the conversation sent to the Decision API and triage (about 3k tokens at 4 characters per token).
export const SNAPSHOT_CHAR_BUDGET = 12_000;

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
  // Keep the newest contiguous turns that fit the budget; older turns, including unprocessed ones, are cut.
  const kept = new Set<SparkTurn>();
  let used = 0;
  for (let i = turns.length - 1; i >= 0; i--) {
    if (used + turns[i].text.length > SNAPSHOT_CHAR_BUDGET) break;
    used += turns[i].text.length;
    kept.add(turns[i]);
  }
  const boundedTurns = turns.filter((turn) => kept.has(turn));
  return {
    turns: boundedTurns,
    unprocessedOwnerCursors: fresh.filter((turn) => kept.has(turn)).map((turn) => turn.cursor),
    droppedTurns: turns.length - boundedTurns.length,
    lastOwnerCursor: last?.cursor ?? null,
    lastOwnerTime: last?.timestamp ?? null,
    idleMinutes: last?.timestamp ? Math.max(0, (now - Date.parse(last.timestamp)) / 60_000) : null,
    hasUnprocessed: !!last && last.cursor !== ackCursor,
  };
}

export interface SparkTurn {
  cursor: string;
  role: "owner" | "assistant";
  text: string;
  timestamp: string | null;
}

export interface SparkSnapshot {
  turns: SparkTurn[];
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
  let last: { cursor: string; timestamp: string | null } | undefined;
  for (const item of entries) {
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
    text = text
      .trim()
      .replace(
        /-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?-----END [^-]*PRIVATE KEY-----/g,
        "[REDACTED:private-key]",
      )
      .replace(
        /\b(?:sk-[A-Za-z0-9_-]{16,}|sb_secret_[A-Za-z0-9_-]{8,}|[0-9]{6,}:[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|lin_api_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]+)\b/g,
        "[REDACTED:token]",
      )
      .replace(/\bBearer\s+[^\s"']+/gi, "Bearer [REDACTED]")
      .replace(
        /\b(?:[A-Za-z][A-Za-z0-9_]*_)?(?:password|passwd|pwd|api[ _-]?key|api[ _-]?secret|access[ _-]?token|refresh[ _-]?token|auth[ _-]?token|client[ _-]?secret|private[ _-]?key|secret[ _-]?key|token)['"]?\s*(?:(?:is(?: set to)?|was(?: set to)?|equals)\s+|[=:]\s*)[^\r\n]+/gi,
        "[REDACTED:credential]",
      );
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
    turns.push({
      cursor: entry.id,
      role: message.role === "user" ? "owner" : "assistant",
      text: text.slice(0, 4000),
      timestamp,
    });
  }
  return {
    turns: turns.slice(-30),
    lastOwnerCursor: last?.cursor ?? null,
    lastOwnerTime: last?.timestamp ?? null,
    idleMinutes: last?.timestamp ? Math.max(0, (now - Date.parse(last.timestamp)) / 60_000) : null,
    hasUnprocessed: !!last && last.cursor !== ackCursor,
  };
}

import { credentialRules, redact } from "@visulima/redact";
import { expect, it, vi } from "vitest";
import { collectSparkSnapshot, SNAPSHOT_CHAR_BUDGET } from "../session.ts";

vi.mock("@visulima/redact", () => ({
  credentialRules: ["credential-rules"],
  redact: vi.fn((text: string) => text),
}));

const entry = (id: string, role: string, content: unknown, timestamp = "2026-12-08T10:00:00Z") => ({
  id,
  type: "message",
  timestamp,
  message: { role, content },
});

it("cuts the oldest processed turns over the character budget and reports how many", () => {
  const long = "x".repeat(4000);
  const entries = [
    entry("a", "user", long),
    entry("b", "assistant", long),
    entry("c", "user", long),
    entry("d", "user", long),
  ];
  const snapshot = collectSparkSnapshot(entries, "a", 0);
  expect(snapshot.turns.map((turn) => turn.cursor)).toEqual(["b", "c", "d"]);
  expect(snapshot.unprocessedOwnerCursors).toEqual(["c", "d"]);
  expect(snapshot.droppedTurns).toBe(1);
});

it("keeps every turn when the conversation fits the budget", () => {
  const entries = [entry("a", "user", "hello"), entry("b", "assistant", "hi")];
  expect(collectSparkSnapshot(entries, null, 0)).toMatchObject({ droppedTurns: 0 });
});

it("exposes only owner turns after the acknowledged entry in branch order", () => {
  const entries = [
    entry("old", "user", "old", "2026-12-08T12:00:00Z"),
    entry("reply", "assistant", "reply"),
    entry("fresh", "user", "fresh", "2026-12-08T09:00:00Z"),
  ];
  expect(collectSparkSnapshot(entries, "old", 0).unprocessedOwnerCursors).toEqual(["fresh"]);
});

it("filters non-visible messages and restores a cursor by native identity", () => {
  const entries = [
    entry("a", "user", "hello"),
    entry("b", "assistant", "visible <!-- secret --> reply"),
    entry("c", "toolResult", "tool"),
    { id: "d", type: "custom", content: "internal" },
    entry("e", "user", "new"),
  ];
  const snapshot = collectSparkSnapshot(entries, "a", Date.parse("2026-12-08T10:15:00Z"));
  expect(snapshot.turns.map((turn) => turn.text)).toEqual(["hello", "visible  reply", "new"]);
  expect(snapshot.lastOwnerCursor).toBe("e");
  expect(snapshot.idleMinutes).toBe(15);
  expect(snapshot.hasUnprocessed).toBe(true);
  expect(collectSparkSnapshot(entries, "e", Date.now()).hasUnprocessed).toBe(false);
});

it("handles empty history and malformed timestamps", () => {
  expect(collectSparkSnapshot([], null, 0)).toMatchObject({
    turns: [],
    lastOwnerCursor: null,
    lastOwnerTime: null,
    idleMinutes: null,
    hasUnprocessed: false,
  });
  expect(collectSparkSnapshot([entry("a", "user", "hello", "bad")], null, 0)).toMatchObject({
    lastOwnerCursor: "a",
    lastOwnerTime: null,
    idleMinutes: null,
    hasUnprocessed: true,
  });
});

it("redacts visible owner and assistant text before emitting turns", () => {
  vi.mocked(redact).mockReturnValueOnce("redacted owner").mockReturnValueOnce("redacted assistant");
  const result = collectSparkSnapshot(
    [entry("a", "user", "owner text"), entry("b", "assistant", "hello\n<!-- hidden -->\nworld")],
    null,
    0,
  );
  expect(vi.mocked(redact)).toHaveBeenCalledWith("owner text", credentialRules);
  expect(vi.mocked(redact)).toHaveBeenCalledWith("hello\nworld", credentialRules);
  expect(result.turns.map((turn) => turn.text)).toEqual(["redacted owner", "redacted assistant"]);
});

it("bounds the serialized snapshot even with oversized entry identities", () => {
  const entries = Array.from({ length: 40 }, (_, i) =>
    entry(`id-${i}`, "user", "\u0000".repeat(10000)),
  );
  entries.push(entry("x".repeat(1_000_000), "user", "invalid identity"));
  const result = collectSparkSnapshot(entries, null, 0);
  expect(result.lastOwnerCursor).toBe("id-2");
  expect(result.turns.map((turn) => turn.cursor)).toEqual(["id-0", "id-1", "id-2"]);
  expect(result.droppedTurns).toBe(37);
  expect(Buffer.byteLength(JSON.stringify(result))).toBeLessThan(1_000_000);
});

it.each([
  ["image-only", [{ type: "image", data: "image", mimeType: "image/png" }]],
  ["attachment marker-only", "[attachments] /tmp\n- image.png"],
  ["voice marker-only", "[voice] delivery: automatic voice"],
])("tracks %s owner input without exposing an empty turn", (_name, content) => {
  const entries = [
    entry("a", "user", "previous", "2026-12-08T09:00:00Z"),
    entry("b", "user", content, "2026-12-08T10:00:00Z"),
  ];
  const snapshot = collectSparkSnapshot(entries, "a", Date.parse("2026-12-08T10:15:00Z"));
  expect(snapshot).toMatchObject({
    lastOwnerCursor: "b",
    lastOwnerTime: "2026-12-08T10:00:00Z",
    idleMinutes: 15,
    hasUnprocessed: true,
  });
  expect(snapshot.turns.map((turn) => turn.cursor)).toEqual(["a"]);
  expect(collectSparkSnapshot(entries, "b", Date.now()).hasUnprocessed).toBe(false);
});

// Acknowledges chunk by chunk, as the triage drill does, until nothing is left unprocessed.
function drain(entries: ReturnType<typeof entry>[]) {
  const chunks: ReturnType<typeof collectSparkSnapshot>[] = [];
  let ack: string | null = null;
  for (let run = 0; run <= entries.length; run++) {
    const snapshot = collectSparkSnapshot(entries, ack, 0);
    if (!snapshot.hasUnprocessed) return chunks;
    chunks.push(snapshot);
    ack = snapshot.lastOwnerCursor;
  }
  throw new Error("Unprocessed history never drained");
}

const size = (snapshot: ReturnType<typeof collectSparkSnapshot>) =>
  snapshot.turns.reduce((sum, turn) => sum + turn.text.length, 0);

it("works through a long unprocessed history in bounded, overlapping chunks", () => {
  const entries = Array.from({ length: 40 }, (_, i) =>
    entry(`${i}`, i % 2 ? "assistant" : "user", "x".repeat(1000), "2026-12-08T10:00:00Z"),
  );
  const chunks = drain(entries);
  expect(chunks.length).toBeGreaterThan(1);
  expect(chunks.flatMap((chunk) => chunk.unprocessedOwnerCursors)).toEqual(
    entries.filter((item) => item.message.role === "user").map((item) => item.id),
  );
  for (const [index, chunk] of chunks.entries()) {
    expect(size(chunk)).toBeLessThanOrEqual(SNAPSHOT_CHAR_BUDGET);
    if (index === 0) continue;
    const previous = chunks[index - 1].turns.map((turn) => turn.cursor);
    expect(previous).toContain(chunk.turns[0].cursor);
  }
});

it("points the owner cursor at the end of the oldest pending chunk, keeping real idle time", () => {
  const entries = Array.from({ length: 8 }, (_, i) =>
    entry(`${i}`, "user", "x".repeat(4000), `2026-12-08T10:0${i}:00Z`),
  );
  const now = Date.parse("2026-12-08T10:17:00Z");
  const snapshot = collectSparkSnapshot(entries, null, now);
  expect(snapshot.unprocessedOwnerCursors).toEqual(["0", "1", "2"]);
  expect(snapshot).toMatchObject({
    lastOwnerCursor: "2",
    lastOwnerTime: "2026-12-08T10:07:00Z",
    idleMinutes: 10,
    hasUnprocessed: true,
  });
  // Triage reads the branch only up to the observed cursor and must find the same chunk there.
  expect(collectSparkSnapshot(entries.slice(0, 3), null, now).unprocessedOwnerCursors).toEqual(
    snapshot.unprocessedOwnerCursors,
  );
});

it("keeps owner turns separated by assistant output longer than the budget", () => {
  const long = "x".repeat(4000);
  const entries = [
    entry("first", "user", "first question"),
    ...Array.from({ length: 5 }, (_, i) => entry(`reply-${i}`, "assistant", long)),
    entry("second", "user", "second question"),
    ...Array.from({ length: 5 }, (_, i) => entry(`later-${i}`, "assistant", long)),
  ];
  const chunks = drain(entries);
  expect(chunks.flatMap((chunk) => chunk.unprocessedOwnerCursors)).toEqual(["first", "second"]);
  expect(chunks[1].turns.map((turn) => turn.cursor)).toContain("reply-4");
  for (const chunk of chunks) expect(size(chunk)).toBeLessThanOrEqual(SNAPSHOT_CHAR_BUDGET);
});

it("FIS-264 (b): a first run on an existing chat takes recent messages only, still in chunks", () => {
  const now = Date.parse("2026-12-08T12:00:00Z");
  const turns = (prefix: string, count: number, minutesAgo: number) =>
    Array.from({ length: count }, (_, i) =>
      entry(
        `${prefix}-${i}`,
        "user",
        "x".repeat(1000),
        new Date(now - (minutesAgo - i) * 60_000).toISOString(),
      ),
    );
  // 90 days old against under an hour old; the recent messages alone exceed one snapshot.
  const entries = [...turns("old", 20, 90 * 24 * 60), ...turns("recent", 20, 50)];
  const chunks: ReturnType<typeof collectSparkSnapshot>[] = [];
  let ack: string | null = null;
  for (let run = 0; run < entries.length; run++) {
    const snapshot = collectSparkSnapshot(entries, ack, now);
    if (!snapshot.hasUnprocessed) break;
    chunks.push(snapshot);
    ack = snapshot.lastOwnerCursor;
  }
  const seen = chunks.flatMap((chunk) => chunk.turns.map((turn) => turn.cursor));
  expect(seen.filter((cursor) => cursor.startsWith("old"))).toEqual([]);
  expect(chunks.length).toBeGreaterThan(1);
  expect(chunks.flatMap((chunk) => chunk.unprocessedOwnerCursors)).toEqual(
    entries.slice(20).map((item) => item.id),
  );
});

it("limits only the first run to recent chat and still reports a cursor to acknowledge", () => {
  const now = Date.parse("2026-12-11T10:00:00Z");
  const entries = [entry("a", "user", "older"), entry("b", "user", "old too")];
  expect(collectSparkSnapshot(entries, null, now)).toMatchObject({
    turns: [],
    unprocessedOwnerCursors: [],
    lastOwnerCursor: "b",
    hasUnprocessed: true,
  });
  expect(collectSparkSnapshot(entries, "a", now).unprocessedOwnerCursors).toEqual(["b"]);
});

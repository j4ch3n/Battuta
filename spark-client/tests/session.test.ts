import { credentialRules, redact } from "@visulima/redact";
import { expect, it, vi } from "vitest";
import { collectSparkSnapshot } from "../session.ts";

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

it("cuts the oldest turns over the character budget and reports how many", () => {
  const long = "x".repeat(4000);
  const entries = [
    entry("a", "user", long),
    entry("b", "assistant", long),
    entry("c", "user", long),
    entry("d", "user", long),
  ];
  const snapshot = collectSparkSnapshot(entries, null, 0);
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
  expect(result.lastOwnerCursor).toBe("id-39");
  expect(result.turns.map((turn) => turn.cursor)).toEqual(["id-37", "id-38", "id-39"]);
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

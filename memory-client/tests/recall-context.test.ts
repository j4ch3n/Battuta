import { describe, expect, test } from "vitest";
import { recallTurns, stripChannelMetadata, worthRecall } from "../recall-context.ts";

let next = 0;
const message = (role: "user" | "assistant", content: string) => ({
  type: "message",
  id: `e${next++}`,
  message: { role, content, stopReason: "stop" },
});

describe("stripChannelMetadata", () => {
  test.each([
    ["[telegram] What about Shidi?\n\n[time] 2026-12-12 01:47:53 +00:00", "What about Shidi?"],
    [
      "[telegram] Thanks\n\n[reply|from:7236046159] the four questions",
      "Thanks\nthe four questions",
    ],
    ["no markers here", "no markers here"],
  ])("%j", (text, expected) => {
    expect(stripChannelMetadata(text)).toBe(expected);
  });
});

describe("worthRecall", () => {
  test.each([
    ["ok", false],
    ["ok thanks!", false],
    ["[telegram] Yes", false],
    ["好的", false],
    ["What about Shidi?", true],
    ["明天提醒我开会", true],
    ["Herald执行情况", true],
  ])("%j → %s", (text, expected) => {
    expect(worthRecall(text)).toBe(expected);
  });
});

describe("recallTurns", () => {
  test("keeps the last three owner turns with the replies between them, current message last", () => {
    const branch = [
      message("user", "[telegram] oldest question"),
      message("assistant", "oldest reply"),
      message("user", "[telegram] second question"),
      message("assistant", "second reply"),
      message("user", "[telegram] third question\n\n[time] 2026-12-12 01:50:00 +00:00"),
      message("assistant", "third reply"),
      { type: "custom_message", id: "m1", customType: "memory-context", content: "Memory: …" },
    ];
    expect(recallTurns(branch, "[telegram] No, in the earlier conversation you taught me")).toEqual(
      [
        { speaker: "owner", text: "second question" },
        { speaker: "assistant", text: "second reply" },
        { speaker: "owner", text: "third question" },
        { speaker: "assistant", text: "third reply" },
        { speaker: "owner", text: "No, in the earlier conversation you taught me" },
      ],
    );
  });

  test("does not repeat a current message the branch already holds", () => {
    const branch = [
      message("assistant", "earlier reply"),
      message("user", "[telegram] current one"),
    ];
    expect(recallTurns(branch, "[telegram] current one")).toEqual([
      { speaker: "assistant", text: "earlier reply" },
      { speaker: "owner", text: "current one" },
    ]);
  });

  test("drops older messages first when the conversation is too long", () => {
    const branch = [
      message("user", "x".repeat(1_500)),
      message("assistant", "y".repeat(1_500)),
      message("user", "recent"),
    ];
    const turns = recallTurns(branch, "z".repeat(2_000));
    expect(turns.map((turn) => turn.text.slice(0, 1))).toEqual(["y", "r", "z"]);
    expect(turns.at(-1)?.text).toHaveLength(2_000);
  });

  test("redacts credentials in the current message", () => {
    const [turn] = recallTurns([], "my api key is sk-abcdefghijklmnopqrstuv");
    expect(turn.text).not.toContain("sk-abcdefghijklmnopqrstuv");
  });
});

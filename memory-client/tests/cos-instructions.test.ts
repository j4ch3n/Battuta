import { readFileSync } from "node:fs";
import { expect, test } from "vitest";

const text = readFileSync(
  new URL("../../bots/cos-bot/AGENTS_dedicated.md", import.meta.url),
  "utf8",
);
const count = (needle: string) => text.split(needle).length - 1;

// Integration contracts with the Telegram bridge and Agent Mail: these literal
// tokens are parsed or loaded by other components, so they must survive edits.
test("CoS dedicated instructions keep a telegram_button marker", () => {
  expect(text).toMatch(/<!-- telegram_button \[.*\] -->/);
});

test.each(["<!-- internal -->", "telegram-bridge"])(
  "CoS dedicated instructions keep %s",
  (token) => {
    expect(count(token)).toBeGreaterThanOrEqual(1);
  },
);

test("the only HTML comments are the intended bridge markers", () => {
  const comments = text.match(/<!--[\s\S]*?-->/g) ?? [];
  const allowed = (c: string) =>
    c === "<!-- internal -->" || /^<!-- telegram_button \[.*\] -->$/.test(c);
  expect(comments.filter((c) => !allowed(c))).toEqual([]);
});

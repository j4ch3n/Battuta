import { readFileSync } from "node:fs";
import { expect, test } from "vitest";

const text = readFileSync(
  new URL("../../bots/cos-bot/AGENTS_dedicated.md", import.meta.url),
  "utf8",
);
const count = (needle: string) => text.split(needle).length - 1;

// Integration contracts with the Telegram bridge and Agent Mail: these literal
// tokens are parsed or loaded by other components, so they must survive edits.
test.each([
  [
    "<!-- telegram_button [{✅ Yes|Self-contained prompt for yes.}{⏸ Not yet|Self-contained prompt for not yet.}] -->",
    1,
  ],
  ["<!-- internal -->", 2],
  ["telegram-bridge", 1],
])("CoS dedicated instructions keep %s exactly %i time(s)", (token, expected) => {
  expect(count(token)).toBe(expected);
});

test("the only HTML comments are the intended bridge markers", () => {
  const comments = text.match(/<!--[\s\S]*?-->/g) ?? [];
  expect(comments.filter((c) => !c.startsWith("<!-- telegram_button ["))).toEqual([
    "<!-- internal -->",
    "<!-- internal -->",
  ]);
  expect(comments).toHaveLength(3);
});

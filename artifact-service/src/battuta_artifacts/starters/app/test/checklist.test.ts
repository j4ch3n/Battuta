import { describe, expect, it } from "vitest";
import { addItem, removeItem, storageKey, toggleItem, type Item } from "../src/lib/checklist";

const base: Item[] = [
  { id: "a", text: "Milk", done: false },
  { id: "b", text: "Eggs", done: true },
];

describe("checklist", () => {
  it.each([[""], ["   "], ["\n\t"]])("ignores blank text %p", (text) => {
    expect(addItem(base, text, "c")).toBe(base);
  });

  it.each([
    ["  Bread  ", "Bread"],
    ["Tea", "Tea"],
  ])("adds trimmed text %p", (text, expected) => {
    const items = addItem(base, text, "c");
    expect(items.at(-1)).toEqual({ id: "c", text: expected, done: false });
  });

  it.each([
    ["a", true],
    ["b", false],
  ])("toggles %s", (id, done) => {
    expect(toggleItem(base, id).find((item) => item.id === id)?.done).toBe(done);
  });

  it.each([
    ["a", ["b"]],
    ["missing", ["a", "b"]],
  ])("removes %s", (id, remaining) => {
    expect(removeItem(base, id).map((item) => item.id)).toEqual(remaining);
  });

  it.each([
    ["/", "checklist", "/checklist"],
    ["/artifacts/a/list/", "checklist", "/artifacts/a/list/checklist"],
  ])("prefixes the key for base %s", (base, name, expected) => {
    expect(storageKey(base, name)).toBe(expected);
  });
});

import { expect, it } from "vitest";
import { topicKey } from "../topic.ts";

it.each([
  ["Rust", "rust"],
  ["  rust. ", "rust"],
  ["the  Rust\tlanguage", "the rust language"],
  ["ｒｕｓｔ", "rust"],
  ["rust?!", "rust"],
])("normalizes %j to %j", (topic, key) => {
  expect(topicKey(topic)).toBe(key);
});

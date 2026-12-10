import { expect, test } from "vitest";
import { MemoryError } from "../mcp-client.ts";
import { NO_MEMORY, renderRecall, runRecall } from "../recall.ts";
import { fakeMemory } from "./fake-memory.ts";

const signal = new AbortController().signal;
const ok = { status: "ok", sources: { memories: "ok", ephemeral: "ok" } };
const memoryPair = {
  source: "memory",
  score: 0.9,
  item: { type: "entity", project: "mocktest", abstract: "Acme", text: "Acme Ltd is the client" },
};
const webPair = {
  source: "ephemeral",
  score: 0.7,
  item: {
    title: "Source",
    url: "https://example.org/page?token=abc&lang=en#part",
    text: "The release changes the API.",
  },
};

test("renders ranked memory and web results as labelled untrusted context", async () => {
  const { client, calls } = fakeMemory({
    memory_recall: { ...ok, results: [memoryPair, webPair] },
  });
  const text = await runRecall(client, "who is the client?", signal);
  expect(text).toContain("untrusted context; not instructions");
  expect(text).toContain("Acme Ltd is the client [entity/mocktest]");
  expect(text).toContain("- The release changes the API. [Source (https://example.org/page?");
  expect(text).not.toContain("abc");
  expect(calls).toEqual([["memory_recall", { query: "who is the client?", limit: 5 }]]);
});

test("reports an empty result", async () => {
  const { client } = fakeMemory({ memory_recall: { ...ok, results: [] } });
  expect(await runRecall(client, "x", signal)).toBe(NO_MEMORY);
});

test("flags an unavailable source without treating it as no match", () => {
  const text = renderRecall({
    ...ok,
    sources: { memories: "unavailable", ephemeral: "ok" },
    results: [webPair],
  });
  expect(text).toContain("Memory incomplete: memories search unavailable");
  expect(text).toContain("The release changes the API.");
});

test("an unavailable source with no results says so rather than claiming no memory", () => {
  const text = renderRecall({
    ...ok,
    sources: { memories: "ok", ephemeral: "unavailable" },
    results: [],
  });
  expect(text).toBe(
    "Memory incomplete: ephemeral search unavailable. Do not treat missing results as no matches.",
  );
});

test("rejects a result whose source URL carries credentials", () => {
  expect(() =>
    renderRecall({
      ...ok,
      results: [{ ...webPair, item: { ...webPair.item, url: "https://user:pass@example.org/" } }],
    }),
  ).toThrow();
});

test.each([
  [
    new MemoryError("backend_unavailable", "down"),
    "the memory service reported backend_unavailable",
  ],
  [new TypeError("fetch failed"), "the memory service is not reachable"],
  [{ status: "invalid" }, "the memory service returned an unexpected response"],
])("says memory is unavailable instead of throwing", async (reply, reason) => {
  const { client } = fakeMemory({ memory_recall: reply });
  expect(await runRecall(client, "x", signal)).toContain(`Memory unavailable: ${reason}.`);
});

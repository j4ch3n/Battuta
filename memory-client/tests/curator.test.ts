import { expect, test, vi } from "vitest";
import { runRecall } from "../recall.ts";
import { fakeMemory } from "./fake-memory.ts";

const data = {
  status: "ok",
  sources: { memories: "ok", ephemeral: "ok" },
  memories: [{ type: "fact", project: "p", abstract: "private candidate", body: "details" }],
  ephemeral: [
    {
      document_id: "abc",
      chunk: 0,
      title: "Source",
      url: "https://example.org/",
      text: "web candidate",
    },
  ],
};
const signal = new AbortController().signal;

test("selects rewritten information and maps all cited sources", async () => {
  const { client, calls } = fakeMemory({ memory_recall: data });
  const runner = vi.fn(() =>
    Promise.resolve(
      JSON.stringify({ items: [{ text: "Combined conclusion", candidate_ids: ["m0", "w0"] }] }),
    ),
  );
  const result = await runRecall(client, "question", signal, runner, [
    { role: "user", text: "previous" },
  ]);
  expect(result).toContain("Combined conclusion");
  expect(result).toContain("fact/p");
  expect(result).toContain("Source");
  expect(result).toContain("https://example.org/");
  expect(result).not.toContain("private candidate");
  expect(calls[0][1]).toEqual({ query: "question", limit: 8 });
  expect(runner).toHaveBeenCalledOnce();
});

test.each([
  { memories: "unavailable", ephemeral: "ok" },
  { memories: "ok", ephemeral: "unavailable" },
  { memories: "unavailable", ephemeral: "unavailable" },
])("reports incomplete recall even without candidates: %j", async (sources) => {
  const { client } = fakeMemory({
    memory_recall: { status: "ok", memories: [], ephemeral: [], sources },
  });
  const result = await runRecall(client, "question", signal);
  expect(result).toContain("Memory incomplete");
  expect(result).not.toContain("no relevant memory");
});

test("passes source failures alongside successful candidates to the curator", async () => {
  const sources = { memories: "unavailable", ephemeral: "ok" };
  const { client } = fakeMemory({ memory_recall: { ...data, memories: [], sources } });
  let request: unknown;
  const result = await runRecall(client, "question", signal, (text) => {
    request = JSON.parse(text) as unknown;
    return Promise.resolve('{"items":[{"text":"Available page","candidate_ids":["w0"]}]}');
  });
  expect(request).toMatchObject({ sources, candidates: [{ id: "w0" }] });
  expect(result).toContain("Available page");
  expect(result).toContain("Memory incomplete");
});

test.each([
  "not json",
  JSON.stringify({ items: [{ text: "leak", candidate_ids: ["unknown"] }] }),
  JSON.stringify({ items: [{ text: "leak", candidate_ids: [] }] }),
  JSON.stringify({ items: [{ text: "x".repeat(8001), candidate_ids: ["m0"] }] }),
])("invalid selection fails closed", async (output) => {
  const { client } = fakeMemory({ memory_recall: data });
  const result = await runRecall(client, "question", signal, () => Promise.resolve(output));
  expect(result).toContain("Memory unavailable");
  expect(result).not.toContain("private candidate");
  expect(result).not.toContain("leak");
});

test("empty selection is successful", async () => {
  const { client } = fakeMemory({ memory_recall: data });
  expect(
    await runRecall(client, "question", signal, () => Promise.resolve('{"items":[]}')),
  ).toContain("no relevant memory");
});

test("model failure does not expose candidates or error details", async () => {
  const { client } = fakeMemory({ memory_recall: data });
  const result = await runRecall(client, "question", signal, () =>
    Promise.reject(new Error("private candidate")),
  );
  expect(result).toContain("Memory unavailable");
  expect(result).not.toContain("private candidate");
});

import type { AssistantMessage } from "@earendil-works/pi-ai";
import { describe, expect, test, vi } from "vitest";
import { MemoryError, type MemoryApi } from "../mcp-client.ts";
import {
  MEMORY_CAP,
  NO_MEMORY,
  preTurnContext,
  SNIPPET_CAP,
  TURN_CHARS,
  WEB_CAP,
} from "../recall.ts";

const signal = new AbortController().signal;
const input = {
  message: "who is the client?",
  turns: [{ speaker: "owner" as const, text: "who is the client?" }],
  projects: ["mocktest"],
  today: "2026-12-12",
};
const mem = (id: string, abstract = `abstract ${id}`, text = `text ${id}`) => ({
  source: "memory",
  id,
  via: "held",
  score: 0.5,
  item: { name: id, type: "entity", project: "mocktest", abstract, text, updated: "2026-12-01" },
});
const web = (id: string, url = "https://example.org/p?sig=abc&lang=en#part") => ({
  source: "ephemeral",
  id,
  via: "reranked",
  score: 0.8,
  item: { title: `Page ${id}`, url, text: `web ${id}` },
});
const found = (
  results: unknown[],
  sources: Record<string, string> = { memories: "ok", ephemeral: "ok", snippets: "ok" },
  snippets: unknown[] = [],
) => ({
  status: results.length || snippets.length ? "ok" : "no_match",
  sources,
  project: null,
  results,
  snippets,
});
const snip = (id: string, score: number) => ({
  id,
  title: `Snippet ${id}`,
  origin: `https://x.test/${id}`,
  summary: `summary ${id}`,
  score,
  matched: { kind: "useful_when", text: `when ${id}` },
});

type Args = Record<string, unknown>;

function service(reply: (name: string, args: Args) => unknown) {
  const calls: [string, Args][] = [];
  const client: MemoryApi = {
    call: vi.fn((name: string, args: Args) => {
      calls.push([name, args]);
      return new Promise((resolve) => resolve(reply(name, args)));
    }),
    uploadArchive: vi.fn(),
  };
  return { client, calls };
}

/** A sub-agent model that makes the given searches, one per turn, then stops. */
function agent(...searches: Args[]) {
  const replies = [...searches.map((args) => [args]), []];
  return vi.fn(() => {
    const calls = replies.shift() ?? [];
    return Promise.resolve({
      role: "assistant",
      content: calls.length
        ? calls.map((args, index) => ({
            type: "toolCall",
            id: `c${index}`,
            name: "memory_search",
            arguments: args,
          }))
        : [{ type: "text", text: "done" }],
      stopReason: calls.length ? "toolUse" : "stop",
    } as unknown as AssistantMessage);
  });
}

describe("preTurnContext", () => {
  test("without a model the message is searched once and every result is shown", async () => {
    const { client, calls } = service(() =>
      found([mem("a", "Acme Ltd is the client", "Signed in 2026."), web("w")]),
    );
    const text = await preTurnContext({ memory: client }, input, signal);
    expect(calls).toEqual([
      [
        "memory_search",
        {
          intent: "who is the client?",
          queries: ["who is the client?"],
          snippets: true,
          exclude: [],
          limit: MEMORY_CAP,
        },
      ],
    ]);
    expect(text).toContain("Searched for: who is the client?");
    expect(text).toContain("- Acme Ltd is the client — Signed in 2026. [entity/mocktest]");
    expect(text).toContain("[Page w (https://example.org/p?sig=%5BREDACTED%5D&lang=en)]");
    expect(text).not.toContain("#part");
  });

  test("the sub-agent's searches are sent as written, the supplement's results lead, capped", async () => {
    const first = Array.from({ length: 6 }, (_, i) => mem(`first${i}`));
    const second = [mem("first0"), ...Array.from({ length: 4 }, (_, i) => mem(`second${i}`))];
    let call = 0;
    const { client, calls } = service(() => found(call++ ? second : first));
    const complete = agent(
      {
        intent: "main",
        queries: ["q1"],
        hypothetical_note: "Fact: x.",
        entities: ["Acme"],
        project: "mocktest",
      },
      { intent: "supplement", queries: ["q2"] },
    );
    const text = (await preTurnContext({ memory: client, complete }, input, signal))!;
    expect(calls[0]).toEqual([
      "memory_search",
      {
        intent: "main",
        queries: ["q1"],
        hypothetical_note: "Fact: x.",
        entities: ["Acme"],
        project: "mocktest",
        snippets: true,
        exclude: [],
        limit: MEMORY_CAP,
      },
    ]);
    expect(calls[1][1].exclude).toEqual(first.map((result) => result.id));
    const shown = text.split("\n").filter((line) => line.startsWith("- abstract"));
    expect(shown).toHaveLength(MEMORY_CAP);
    expect(shown[0]).toContain("abstract first0");
    expect(shown[1]).toContain("abstract second0");
    expect(text).toContain("Searched for: main; supplement");
  });

  test("no search from the sub-agent means nothing to inject", async () => {
    const { client, calls } = service(() => found([]));
    expect(
      await preTurnContext({ memory: client, complete: agent() }, input, signal),
    ).toBeUndefined();
    expect(calls).toEqual([]);
  });

  test("a failed sub-agent model falls back to one direct search", async () => {
    const { client, calls } = service(() => found([mem("a")]));
    const complete = vi.fn(() => Promise.reject(new Error("model down")));
    expect(await preTurnContext({ memory: client, complete }, input, signal)).toContain(
      "abstract a",
    );
    expect(calls.map(([, args]) => args.intent)).toEqual(["who is the client?"]);
  });

  test("a memory service failure is not retried", async () => {
    const { client, calls } = service(() =>
      Promise.reject(new MemoryError("backend_unavailable", "down")),
    );
    await expect(
      preTurnContext(
        { memory: client, complete: agent({ intent: "x", queries: ["x"] }) },
        input,
        signal,
      ),
    ).rejects.toBeInstanceOf(MemoryError);
    expect(calls).toHaveLength(1);
  });

  test("snippets come back on each memory_search, with exclusions carried into the supplement", async () => {
    let call = 0;
    const memory = service(() =>
      call++
        ? found([mem("a")], undefined, [snip("s3", 0.6)])
        : found([mem("a")], undefined, [snip("s1", 0.9), snip("s2", 0.5)]),
    );
    const complete = agent(
      { intent: "main", queries: ["q1"], hypothetical_note: "Fact: y.", entities: ["Acme"] },
      { intent: "supplement", queries: ["q2"] },
    );
    const text = (await preTurnContext(
      { memory: memory.client, snippetsAsked: true, complete },
      input,
      signal,
    ))!;
    expect(memory.calls[0][1]).toMatchObject({ snippets: true, entities: ["Acme"] });
    expect(memory.calls[1][1].exclude).toEqual(["a", "s1", "s2"]);
    expect(text.match(/\(snippet /g)).toHaveLength(SNIPPET_CAP);
    expect(text.indexOf("Snippet s3")).toBeLessThan(text.indexOf("Snippet s1"));
    expect(text).not.toContain("Snippet s2");
    expect(text).toContain("snippet_read");
  });

  test("snippets are requested by default and left out only when the caller says so", async () => {
    const memory = service(() => found([mem("a")]));
    await preTurnContext({ memory: memory.client }, input, signal);
    await preTurnContext({ memory: memory.client, snippetsAsked: false }, input, signal);
    expect(memory.calls[0][1]).toHaveProperty("snippets", true);
    expect(memory.calls[1][1]).not.toHaveProperty("snippets");
  });

  test.each([
    ["memories only", [mem("a")], [], 1],
    ["memories and web", [mem("a"), web("w1")], [], 2],
    ["snippets only", [], [snip("s1", 0.7)], 1],
    ["all three", [mem("a"), web("w1")], [snip("s1", 0.7)], 3],
  ])(
    "a source with no results leaves no section: %s",
    async (_, results, snippetResults, sections) => {
      const memory = service(() => found(results, undefined, snippetResults));
      const text = (await preTurnContext(
        { memory: memory.client, snippetsAsked: true },
        input,
        signal,
      ))!;
      const [, , ...body] = text.split("\n");
      expect(body.filter((line) => line.endsWith(":"))).toHaveLength(sections);
    },
  );

  test("web passages have their own cap beside the memories", async () => {
    const { client } = service(() =>
      found([
        ...Array.from({ length: MEMORY_CAP }, (_, i) => mem(`m${i}`)),
        web("w1"),
        web("w2"),
        web("w3"),
      ]),
    );
    const text = (await preTurnContext({ memory: client }, input, signal))!;
    expect(text.match(/\[entity\/mocktest\]/g)).toHaveLength(MEMORY_CAP);
    expect(text.match(/\[Page w/g)).toHaveLength(WEB_CAP);
  });

  test.each([
    [
      "an unavailable memory source",
      found([], { memories: "unavailable", ephemeral: "ok", snippets: "ok" }),
      false,
      "memories",
    ],
    [
      "a failed snippet search",
      found([], { memories: "ok", ephemeral: "ok", snippets: "unavailable" }),
      true,
      "snippets",
    ],
  ])("%s is reported, not read as no matches", async (_label, reply, snippetsAsked, name) => {
    const memory = service(() => reply);
    const text = await preTurnContext({ memory: memory.client, snippetsAsked }, input, signal);
    expect(text).toBe(
      `Memory incomplete: ${name} search unavailable. Do not treat missing results as no matches.`,
    );
  });

  test("nothing found reads as no relevant memory", async () => {
    const { client } = service(() => found([]));
    expect(await preTurnContext({ memory: client }, input, signal)).toBe(NO_MEMORY);
  });

  test("a memory from another project is grouped under that project's name", async () => {
    const base = mem("o", "Linth uses Postgres", "Chosen in 2026.");
    const other = { ...base, item: { ...base.item, project: "linth", scope: "other" } };
    const { client } = service(() => found([other]));
    const text = (await preTurnContext({ memory: client }, input, signal))!;
    expect(text).toContain("(linth)\n- Linth uses Postgres — Chosen in 2026. [entity/linth]");
    expect(text).not.toContain("Long-term memories:");
  });

  test("a memory from the chosen project keeps the plain tag", async () => {
    const base = mem("c", "Acme Ltd is the client", "Signed in 2026.");
    const chosen = { ...base, item: { ...base.item, scope: "chosen" } };
    const { client } = service(() => found([chosen]));
    const text = (await preTurnContext({ memory: client }, input, signal))!;
    expect(text).toContain(
      "Long-term memories:\n- Acme Ltd is the client — Signed in 2026. [entity/mocktest]",
    );
    expect(text).not.toContain("Ideas from other projects");
  });

  test("a credentialed source URL is rejected", async () => {
    const { client } = service(() => found([web("w", "https://user:pass@example.org/")]));
    await expect(preTurnContext({ memory: client }, input, signal)).rejects.toThrow(
      "invalid source",
    );
  });
});

test("memory lines stop at the per-turn budget, whole and in rank order", async () => {
  const long = "x".repeat(1_500);
  const { client } = service(() =>
    found(Array.from({ length: MEMORY_CAP }, (_, i) => mem(`m${i}`, `abstract m${i}`, long))),
  );
  const text = (await preTurnContext({ memory: client }, input, signal))!;
  const lines = text.split("\n").filter((line) => line.startsWith("- "));
  expect(lines.length).toBeGreaterThan(0);
  expect(lines.length).toBeLessThan(MEMORY_CAP);
  expect(lines[0]).toContain("abstract m0");
  expect(lines.every((line) => line.endsWith("[entity/mocktest]"))).toBe(true);
  expect(lines.reduce((sum, line) => sum + line.length, 0)).toBeLessThanOrEqual(TURN_CHARS);
});

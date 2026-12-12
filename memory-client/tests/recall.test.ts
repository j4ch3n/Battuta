import type { AssistantMessage } from "@earendil-works/pi-ai";
import { describe, expect, test, vi } from "vitest";
import { MemoryError, type MemoryApi } from "../mcp-client.ts";
import { MEMORY_CAP, NO_MEMORY, preTurnContext, SNIPPET_CAP } from "../recall.ts";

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
  sources: Record<string, string> = { memories: "ok", ephemeral: "ok" },
) => ({
  status: results.length ? "ok" : "no_match",
  sources,
  project: null,
  results,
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

  test("snippets are searched with every query, merged, thresholded and capped", async () => {
    const memory = service(() => found([mem("a")]));
    const snippets = service((_name, args) => ({
      results:
        args.query === "q1"
          ? [snip("s1", 0.6), snip("low", 0.2)]
          : [snip("s1", 0.7), snip("s2", 0.5), snip("s3", 0.46)],
    }));
    const complete = agent({ intent: "main", queries: ["q1"], hypothetical_note: "Fact: y." });
    const text = (await preTurnContext(
      { memory: memory.client, snippets: snippets.client, complete },
      input,
      signal,
    ))!;
    expect(snippets.calls.map(([, args]) => args.query)).toEqual(["q1", "Fact: y."]);
    expect(text.match(/\(snippet /g)).toHaveLength(SNIPPET_CAP);
    expect(text).toContain("Snippet s1 (snippet s1");
    expect(text).not.toContain("Snippet low");
    expect(text).toContain("snippet_read");
  });

  test.each([
    [
      "an unavailable memory source",
      found([], { memories: "unavailable", ephemeral: "ok" }),
      {},
      "memories",
    ],
    ["a failed snippet search", found([]), { snippets: true }, "snippets"],
  ])("%s is reported, not read as no matches", async (_label, reply, options, name) => {
    const memory = service(() => reply);
    const snippets = service(() => Promise.reject(new Error("down")));
    const text = await preTurnContext(
      { memory: memory.client, ...("snippets" in options ? { snippets: snippets.client } : {}) },
      input,
      signal,
    );
    expect(text).toBe(
      `Memory incomplete: ${name} search unavailable. Do not treat missing results as no matches.`,
    );
  });

  test("nothing found reads as no relevant memory", async () => {
    const { client } = service(() => found([]));
    expect(await preTurnContext({ memory: client }, input, signal)).toBe(NO_MEMORY);
  });

  test("a credentialed source URL is rejected", async () => {
    const { client } = service(() => found([web("w", "https://user:pass@example.org/")]));
    await expect(preTurnContext({ memory: client }, input, signal)).rejects.toThrow(
      "invalid source",
    );
  });
});

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { afterEach, expect, test, vi } from "vitest";
vi.mock("../projects.ts", () => ({
  loadProjectCatalog: vi.fn(() => Promise.resolve(["mocktest"])),
}));
import memoryClient from "../index.ts";
import type { MemoryClient } from "../mcp-client.ts";
import { fakeMemory } from "./fake-memory.ts";

afterEach(() => vi.unstubAllEnvs());

/** Snippet search stub, so no test reaches the real snippet service. */
const snippetService = (results: unknown[] = []) =>
  fakeMemory({ snippet_search: { results } }).client;

type Handler = (event: unknown, ctx: unknown) => unknown;
interface Injected {
  message: { content: string; details: { request_id: string } };
}

function fakePi(branch: unknown[] = []) {
  const handlers = new Map<string, Handler>();
  const tools = new Map<string, unknown>();
  const pi = {
    on: (name: string, handler: Handler) => handlers.set(name, handler),
    registerTool: (tool: { name: string }) => tools.set(tool.name, tool),
  } as unknown as ExtensionAPI;
  const ctx = {
    ui: { setStatus: vi.fn() },
    sessionManager: { getSessionId: () => "s1", getBranch: () => branch },
  };
  const handle = (name: string, event: unknown) => handlers.get(name)!(event, ctx);
  return { pi, handlers, tools, handle };
}

test("captures successful CoS fetch results", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  const fetcher = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ ok: true, data: { id: "page", created: true } }), {
      headers: { "content-type": "application/json" },
    }),
  );
  try {
    const { pi, handle } = fakePi();
    memoryClient(pi, fakeMemory({}).client as MemoryClient);
    await handle("tool_result", {
      toolName: "fetch_content",
      input: { url: "https://example.org/" },
      content: [],
      structuredContent: {
        urls: [{ url: "https://example.org/", title: "Example", content: "Full text" }],
      },
    });
    expect(fetcher).toHaveBeenCalledOnce();
    expect(JSON.parse(fetcher.mock.calls[0][1]?.body as string)).toMatchObject({
      producer: "cos",
      content: "Full text",
    });
  } finally {
    fetcher.mockRestore();
  }
});

test("injects the owner card and recalls before each owner message", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { client, calls } = fakeMemory({
    memory_profile: { status: "ok", body: "Jason, CEO of Fiscum." },
    memory_project_descriptions: { descriptions: { mocktest: "Banking prototype" } },
    memory_search: {
      status: "ok",
      sources: { memories: "ok", ephemeral: "ok" },
      project: null,
      results: [
        {
          source: "memory",
          id: "mocktest-entity-acme-ltd",
          via: "held",
          score: 0.9,
          item: {
            type: "entity",
            project: "mocktest",
            abstract: "Acme Ltd",
            text: "Acme Ltd is the client",
          },
        },
      ],
    },
  });
  const { pi, tools, handle } = fakePi();
  memoryClient(pi, client as MemoryClient, snippetService(), () => undefined);
  expect([...tools.keys()]).toEqual(["memory_recall", "memory_types"]);
  await handle("session_start", {});
  const sections: Record<string, string> = {};
  const event = {
    messageType: "user",
    prompt: "who is the MockTest client?",
    systemPromptOptions: { sections },
  };
  const result = (await handle("before_agent_start", event)) as Injected;
  expect(sections["owner-profile"]).toContain("- mocktest — Banking prototype");
  expect(result.message.content).toContain("Acme Ltd is the client [entity/mocktest]");
  expect(calls.at(-1)).toEqual([
    "memory_search",
    {
      intent: "who is the MockTest client?",
      queries: ["who is the MockTest client?"],
      exclude: [],
      limit: 8,
    },
  ]);
  const context = handle("context", {
    messages: [
      { role: "custom", customType: "memory-context", details: { request_id: "old" } },
      { role: "custom", customType: "memory-context", details: result.message.details },
      { role: "user", content: "hi" },
    ],
  }) as { messages: unknown[] };
  expect(context.messages).toHaveLength(2);
});

function hangingClient() {
  const client = {
    call: vi.fn((name: string, _args: unknown, signal: AbortSignal) => {
      if (name !== "memory_search") return Promise.resolve({});
      return new Promise((_, reject) =>
        signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true }),
      );
    }),
    uploadArchive: vi.fn(),
  };
  return client;
}

test("a newer turn cancels the previous recall", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { pi, handle } = fakePi();
  const client = hangingClient();
  memoryClient(pi, client as unknown as MemoryClient, snippetService(), () => undefined);
  const event = {
    messageType: "user",
    prompt: "current question about Acme",
    systemPromptOptions: { sections: {} },
  };
  const first = handle("before_agent_start", event);
  await vi.waitFor(() => expect(client.call).toHaveBeenCalledTimes(1));
  const firstSignal = (client.call.mock.calls[0] as unknown[])[2] as AbortSignal;
  client.call.mockImplementation(() =>
    Promise.resolve({
      status: "no_match",
      sources: { memories: "ok" },
      project: null,
      results: [],
    }),
  );
  const second = handle("before_agent_start", event);
  expect(await first).toBeUndefined();
  expect(firstSignal.aborted).toBe(true);
  expect(((await second) as Injected).message.content).toContain("no relevant memory");
});

test("the shared deadline cancels recall and reports an unavailable memory", async () => {
  vi.useFakeTimers();
  const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(new DOMException("Timed out", "TimeoutError")), ms);
    return controller.signal;
  });
  try {
    vi.stubEnv("AGENT_ROLE", "cos");
    const { pi, handle } = fakePi();
    const client = hangingClient();
    memoryClient(pi, client as unknown as MemoryClient, snippetService(), () => undefined);
    const pending = handle("before_agent_start", {
      messageType: "user",
      prompt: "current question about Acme",
      systemPromptOptions: { sections: {} },
    });
    await vi.waitFor(() => expect(client.call).toHaveBeenCalledTimes(1));
    await vi.advanceTimersByTimeAsync(60_000);
    const signal = (client.call.mock.calls[0] as unknown[])[2] as AbortSignal;
    expect(signal.aborted).toBe(true);
    expect(((await pending) as Injected).message.content).toContain(
      "Memory unavailable: the memory lookup timed out",
    );
  } finally {
    timeout.mockRestore();
    vi.useRealTimers();
  }
});

test("a message too short to mean anything skips recall", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { client, calls } = fakeMemory({});
  const { pi, handle } = fakePi();
  memoryClient(pi, client as MemoryClient, snippetService(), () => undefined);
  const event = {
    messageType: "user",
    prompt: "[telegram] ok thanks",
    systemPromptOptions: { sections: {} },
  };
  expect(await handle("before_agent_start", event)).toBeUndefined();
  expect(calls).toEqual([]);
});

test("the sub-agent reads the conversation; when it searches nothing the previous context stays", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  const branch = [
    {
      type: "message",
      id: "e1",
      message: { role: "user", content: "[telegram] What about Shidi?" },
    },
    {
      type: "message",
      id: "e2",
      message: { role: "assistant", content: "He is useful on research.", stopReason: "stop" },
    },
  ];
  const { client } = fakeMemory({
    memory_search: { status: "no_match", sources: { memories: "ok" }, project: null, results: [] },
  });
  const { pi, handle } = fakePi(branch);
  const seen: string[] = [];
  const complete = vi.fn((context: { messages: { content: unknown }[] }) => {
    seen.push(context.messages[0].content as string);
    const search = seen.length === 1;
    return Promise.resolve({
      role: "assistant",
      content: search
        ? [
            {
              type: "toolCall",
              id: "c1",
              name: "memory_search",
              arguments: { intent: "Shidi", queries: ["Shidi"] },
            },
          ]
        : [{ type: "text", text: "done" }],
      stopReason: search ? "toolUse" : "stop",
    });
  });
  memoryClient(pi, client as MemoryClient, snippetService(), () => complete as never);
  const event = (prompt: string) => ({
    messageType: "user",
    prompt,
    systemPromptOptions: { sections: {} },
  });
  const first = (await handle(
    "before_agent_start",
    event("[telegram] What do you think now?"),
  )) as Injected;
  expect((JSON.parse(seen[0]) as { conversation: unknown }).conversation).toEqual([
    { speaker: "owner", text: "What about Shidi?" },
    { speaker: "assistant", text: "He is useful on research." },
    { speaker: "owner", text: "What do you think now?" },
  ]);
  complete.mockImplementation(() =>
    Promise.resolve({
      role: "assistant",
      content: [{ type: "text", text: "done" }],
      stopReason: "stop",
    }),
  );
  expect(
    await handle("before_agent_start", event("[telegram] Send it to the team now")),
  ).toBeUndefined();
  const context = handle("context", {
    messages: [{ role: "custom", customType: "memory-context", details: first.message.details }],
  }) as { messages: unknown[] };
  expect(context.messages).toHaveLength(1);
});

test("registers nothing outside CoS", () => {
  vi.stubEnv("AGENT_ROLE", "manager");
  const { pi, tools, handlers } = fakePi();
  memoryClient(pi, fakeMemory({}).client as MemoryClient);
  expect(tools.size + handlers.size).toBe(0);
});

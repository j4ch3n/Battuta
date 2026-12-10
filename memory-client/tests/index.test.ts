import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { afterEach, expect, test, vi } from "vitest";
vi.mock("../projects.ts", () => ({
  loadProjectCatalog: vi.fn(() => Promise.resolve(["mocktest"])),
}));
import memoryClient from "../index.ts";
import type { MemoryClient } from "../mcp-client.ts";
import { fakeMemory } from "./fake-memory.ts";

afterEach(() => vi.unstubAllEnvs());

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
    memory_recall: {
      status: "ok",
      sources: { memories: "ok", ephemeral: "ok" },
      ephemeral: [],
      memories: [
        { type: "entity", project: "mocktest", abstract: "Acme Ltd is the client", body: "" },
      ],
    },
  });
  const { pi, tools, handle } = fakePi();
  memoryClient(pi, client as MemoryClient, () =>
    Promise.resolve(
      JSON.stringify({ items: [{ text: "Acme Ltd is the client", candidate_ids: ["m0"] }] }),
    ),
  );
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
    "memory_recall",
    { query: "who is the MockTest client?", limit: 8 },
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

test("selection gets redacted visible history but not the current message", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  const branch = [
    { id: "a", type: "message", message: { role: "user", content: "Bearer secret-value" } },
    {
      id: "b",
      type: "message",
      message: { role: "assistant", content: [{ type: "text", text: "visible <!-- hidden -->" }] },
    },
    { id: "c", type: "message", message: { role: "user", content: "current" } },
  ];
  const { pi, handle } = fakePi(branch);
  const { client } = fakeMemory({
    memory_recall: {
      status: "ok",
      sources: { memories: "ok", ephemeral: "ok" },
      memories: [{ type: "fact", project: "p", abstract: "a", body: "" }],
      ephemeral: [],
    },
  });
  const runner = vi.fn((_request: string, _signal: AbortSignal) => Promise.resolve('{"items":[]}'));
  memoryClient(pi, client as MemoryClient, runner);
  await handle("before_agent_start", {
    messageType: "user",
    prompt: "current",
    systemPromptOptions: { sections: {} },
  });
  const request = JSON.parse(runner.mock.calls[0][0]) as { recent: unknown };
  expect(request.recent).toEqual([
    { role: "user", text: "Bearer [REDACTED]" },
    { role: "assistant", text: "visible" },
  ]);
});

test("a newer turn cancels the previous selection", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { pi, handle } = fakePi();
  const { client } = fakeMemory({
    memory_recall: {
      status: "ok",
      sources: { memories: "ok", ephemeral: "ok" },
      memories: [{ type: "fact", project: "p", abstract: "a", body: "" }],
      ephemeral: [],
    },
  });
  let firstSignal: AbortSignal | undefined;
  const runner = vi.fn((_request: string, signal: AbortSignal) => {
    if (!firstSignal) {
      firstSignal = signal;
      return new Promise<string>((_, reject) =>
        signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true }),
      );
    }
    return Promise.resolve('{"items":[]}');
  });
  memoryClient(pi, client as MemoryClient, runner);
  const event = { messageType: "user", prompt: "current", systemPromptOptions: { sections: {} } };
  const first = handle("before_agent_start", event);
  await vi.waitFor(() => expect(firstSignal).toBeDefined());
  const second = handle("before_agent_start", event);
  expect(await first).toBeUndefined();
  expect(firstSignal?.aborted).toBe(true);
  expect(((await second) as Injected).message.content).toContain("no relevant memory");
});

test("the shared deadline cancels selection and reports an unavailable memory", async () => {
  vi.useFakeTimers();
  const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
    const controller = new AbortController();
    setTimeout(() => controller.abort(new DOMException("Timed out", "TimeoutError")), ms);
    return controller.signal;
  });
  try {
    vi.stubEnv("AGENT_ROLE", "cos");
    const { pi, handle } = fakePi();
    const { client } = fakeMemory({
      memory_recall: {
        status: "ok",
        sources: { memories: "ok", ephemeral: "ok" },
        memories: [{ type: "fact", project: "p", abstract: "a", body: "" }],
        ephemeral: [],
      },
    });
    let selectionSignal: AbortSignal | undefined;
    memoryClient(pi, client as MemoryClient, (_request, signal) => {
      selectionSignal = signal;
      return new Promise(() => {});
    });
    const pending = handle("before_agent_start", {
      messageType: "user",
      prompt: "current",
      systemPromptOptions: { sections: {} },
    });
    await Promise.resolve();
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(selectionSignal?.aborted).toBe(true);
    expect(((await pending) as Injected).message.content).toContain("Memory unavailable");
  } finally {
    timeout.mockRestore();
    vi.useRealTimers();
  }
});

test("registers nothing outside CoS", () => {
  vi.stubEnv("AGENT_ROLE", "manager");
  const { pi, tools, handlers } = fakePi();
  memoryClient(pi, fakeMemory({}).client as MemoryClient);
  expect(tools.size + handlers.size).toBe(0);
});

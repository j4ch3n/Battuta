import { beforeEach, expect, it, vi } from "vitest";
import { runSparkWorker } from "../worker.ts";

type ToolEvent = { toolName: string; input: Record<string, unknown>; isError?: boolean };
type ToolBlock = { block: true; reason: string } | undefined;
type Hook = (event: ToolEvent) => ToolBlock;
interface FakePi {
  on: (name: string, handler: Hook) => void;
}
type Loader = {
  options: { extensionFactories: ((pi: FakePi) => void)[]; [key: string]: unknown };
};

const sdk = vi.hoisted(() => {
  let listener: (event: { type: string }) => void = () => {};
  const session = {
    bindExtensions: vi.fn(() => Promise.resolve()),
    getActiveToolNames: vi.fn(() => ["fetch_content"]),
    setActiveToolsByName: vi.fn((_names: string[]) => {}),
    steer: vi.fn((_text: string) => Promise.resolve()),
    subscribe: vi.fn((fn: typeof listener) => {
      listener = fn;
      return () => {};
    }),
    prompt: vi.fn((_text: string) => Promise.resolve()),
    abort: vi.fn(() => Promise.resolve()),
    dispose: vi.fn(),
    messages: [] as { role: string; stopReason?: string }[],
    extensionRunner: { emit: vi.fn(() => Promise.resolve()) },
  };
  return {
    session,
    create: vi.fn((_options: unknown) => Promise.resolve({ session })),
    reload: vi.fn(() => Promise.resolve()),
    loaders: [] as { options: unknown }[],
    emit: (event: { type: string }) => listener(event),
  };
});
const loader = (index: number) => sdk.loaders[index] as unknown as Loader;

vi.mock("@earendil-works/pi-coding-agent", () => ({
  SessionManager: { inMemory: vi.fn(() => ({})) },
  DefaultResourceLoader: class {
    constructor(public options: unknown) {
      sdk.loaders.push(this);
    }
    reload = sdk.reload;
    getExtensions = () => ({ errors: [] });
  },
  createAgentSession: sdk.create,
}));

beforeEach(() => {
  vi.clearAllMocks();
  sdk.session.prompt.mockReset().mockResolvedValue(undefined);
  sdk.session.steer.mockReset().mockResolvedValue(undefined);
  sdk.session.setActiveToolsByName.mockReset();
  sdk.reload.mockReset().mockResolvedValue(undefined);
  sdk.create.mockReset().mockResolvedValue({ session: sdk.session });
  sdk.session.extensionRunner.emit.mockReset().mockResolvedValue(undefined);
  sdk.session.abort.mockReset().mockResolvedValue(undefined);
  sdk.loaders.length = 0;
  sdk.session.messages.length = 0;
});

const signal = () => new AbortController().signal;

it("rejects an already aborted run", async () => {
  const aborted = AbortSignal.abort();
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: aborted }),
  ).rejects.toThrow();
});

it("uses a fresh restricted session and disposes it", async () => {
  await runSparkWorker({ mode: "triage", prompt: "test", tools: [], signal: signal() });
  expect(sdk.loaders[0].options).toMatchObject({
    noExtensions: true,
    noSkills: true,
    noPromptTemplates: true,
    noContextFiles: true,
  });
  expect(sdk.create).toHaveBeenCalledWith(expect.objectContaining({ tools: [], customTools: [] }));
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("limits exploration fetches to unauthenticated HTTP URLs", async () => {
  await runSparkWorker({ mode: "explore", prompt: "test", tools: [], signal: signal() });
  const factory = loader(0).options.extensionFactories[0];
  let guard: Hook = () => undefined;
  factory({
    on: (event: string, handler: Hook) => {
      if (event === "tool_call") guard = handler;
    },
  });
  for (const input of [
    { url: "/tmp/private" },
    { url: "https://example.com", auth: true },
    { url: "https://example.com", forceClone: true },
    { url: "https://user:pass@example.com" },
  ]) {
    expect(guard({ toolName: "fetch_content", input })).toMatchObject({ block: true });
  }
  const input: Record<string, unknown> = { url: "https://example.com" };
  expect(guard({ toolName: "fetch_content", input })).toBeUndefined();
  expect(input).toMatchObject({ mode: "raw", redirects: "same-origin" });
});

it("observes only successful permitted exploration fetches", async () => {
  const onFetchedUrl = vi.fn();
  await runSparkWorker({ mode: "explore", prompt: "", tools: [], signal: signal(), onFetchedUrl });
  const hooks: Record<string, Hook> = {};
  loader(0).options.extensionFactories[0]({
    on: (name: string, handler: Hook) => {
      hooks[name] = handler;
    },
  });
  const fetch = (url: string, isError: boolean) => {
    const event = { toolName: "fetch_content", input: { url }, isError, content: [] };
    if (!hooks.tool_call(event)?.block) hooks.tool_result(event);
  };
  fetch("https://example.com/page", false);
  fetch("https://example.com/failure", true);
  fetch("https://user:password@example.com", false);
  hooks.tool_result({ toolName: "other", input: { url: "https://example.com" }, isError: false });
  expect(onFetchedUrl).toHaveBeenCalledExactlyOnceWith("https://example.com/page");

  await runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: signal(), onFetchedUrl });
  expect(loader(1).options.extensionFactories).toEqual([]);
  expect(onFetchedUrl).toHaveBeenCalledTimes(1);
});

it("captures exploration fetches through the local memory service", async () => {
  const fetch = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ ok: true, data: { id: "id", created: true } })),
    );
  try {
    await runSparkWorker({ mode: "explore", prompt: "", tools: [], signal: signal() });
    const hooks: Record<string, Hook> = {};
    loader(0).options.extensionFactories[0]({
      on: (name, handler) => {
        hooks[name] = handler;
      },
    });
    await (hooks.tool_result as unknown as (event: unknown) => Promise<unknown>)({
      toolName: "fetch_content",
      input: { url: "https://example.com", mode: "raw" },
      content: [{ type: "text", text: "page" }],
      structuredContent: {
        urls: [{ url: "https://example.com", content: "page", mimeType: "text/html" }],
      },
      isError: false,
    });
    expect(fetch).toHaveBeenCalledOnce();
    expect(JSON.parse(fetch.mock.calls[0][1]?.body as string)).toMatchObject({
      content: "page",
      producer: "spark",
    });
  } finally {
    fetch.mockRestore();
  }
});

it("disposes after a prompt failure", async () => {
  sdk.session.prompt.mockRejectedValueOnce(new Error("failed"));
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: signal() }),
  ).rejects.toThrow("failed");
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("fails closed if the web extension did not register fetch", async () => {
  sdk.session.getActiveToolNames.mockReturnValueOnce([]);
  await expect(
    runSparkWorker({ mode: "explore", prompt: "", tools: [], signal: signal() }),
  ).rejects.toThrow("Web fetch is unavailable");
  expect(sdk.session.prompt).not.toHaveBeenCalled();
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("aborts and disposes when the caller aborts", async () => {
  const controller = new AbortController();
  sdk.session.prompt.mockImplementationOnce(() => {
    controller.abort();
    return Promise.resolve();
  });
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: controller.signal }),
  ).rejects.toThrow();
  expect(sdk.session.abort).toHaveBeenCalledOnce();
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("has no wall-clock limit: a slow run is not aborted by time alone", async () => {
  vi.useFakeTimers();
  try {
    let finish!: () => void;
    sdk.session.prompt.mockImplementationOnce(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
    );
    const run = runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: signal() });
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(sdk.session.abort).not.toHaveBeenCalled();
    finish();
    await expect(run).resolves.toEqual({ roundsUsed: 0, budgetExhausted: false });
  } finally {
    vi.useRealTimers();
  }
});

it("ends a run that used its rounds and reports the budget was exhausted", async () => {
  sdk.session.prompt.mockImplementationOnce(() => {
    for (let i = 0; i < 3; i++) sdk.emit({ type: "turn_end" });
    return Promise.resolve();
  });
  const result = await runSparkWorker({
    mode: "triage",
    prompt: "",
    tools: [],
    signal: signal(),
    roundBudget: 3,
  });
  expect(result).toEqual({ roundsUsed: 3, budgetExhausted: true });
  expect(sdk.session.abort).toHaveBeenCalledOnce();
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("reports a run that finishes within its budget as not exhausted", async () => {
  sdk.session.prompt.mockImplementationOnce(() => {
    sdk.emit({ type: "turn_end" });
    return Promise.resolve();
  });
  const result = await runSparkWorker({
    mode: "triage",
    prompt: "",
    tools: [],
    signal: signal(),
    roundBudget: 3,
  });
  expect(result).toEqual({ roundsUsed: 1, budgetExhausted: false });
  expect(sdk.session.abort).not.toHaveBeenCalled();
});

it("narrows to the finish tool on the last round and steers the model to conclude", async () => {
  sdk.session.prompt.mockImplementationOnce(() => {
    sdk.emit({ type: "turn_end" });
    expect(sdk.session.setActiveToolsByName).not.toHaveBeenCalled();
    sdk.emit({ type: "turn_end" });
    expect(sdk.session.setActiveToolsByName).toHaveBeenCalledOnce();
    sdk.emit({ type: "turn_end" });
    return Promise.resolve();
  });
  const result = await runSparkWorker({
    mode: "explore",
    prompt: "",
    tools: [],
    signal: signal(),
    finishTool: "finish_exploration",
    roundBudget: 3,
  });
  expect(result.budgetExhausted).toBe(true);
  expect(sdk.session.setActiveToolsByName).toHaveBeenCalledExactlyOnceWith(["finish_exploration"]);
  expect(sdk.session.steer).toHaveBeenCalledOnce();
  expect(sdk.session.steer.mock.calls[0][0]).toContain("final research round");
});

it("rejects overlapping runs while one is active", async () => {
  let finish!: () => void;
  sdk.session.prompt.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const first = runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: signal() });
  await vi.waitFor(() => expect(sdk.session.prompt).toHaveBeenCalledOnce());
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: signal() }),
  ).rejects.toThrow("already running");
  finish();
  await first;
});

it("fails when the last assistant message ended in error", async () => {
  sdk.session.messages.push({ role: "assistant", stopReason: "error" });
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: signal() }),
  ).rejects.toThrow("Spark worker failed");
});

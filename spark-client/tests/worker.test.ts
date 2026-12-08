import { beforeEach, expect, it, vi } from "vitest";
import { runSparkWorker } from "../worker.ts";

const sdk = vi.hoisted(() => {
  let listener: (event: { type: string }) => void = () => {};
  const session = {
    bindExtensions: vi.fn(async () => {}),
    getActiveToolNames: vi.fn(() => ["fetch_content"]),
    subscribe: vi.fn((fn: typeof listener) => {
      listener = fn;
      return () => {};
    }),
    prompt: vi.fn(async () => {}),
    abort: vi.fn(async () => {}),
    dispose: vi.fn(),
    messages: [],
    extensionRunner: { emit: vi.fn(async () => {}) },
  };
  return {
    session,
    create: vi.fn(async () => ({ session })),
    loaders: [] as any[],
    emit: (event: { type: string }) => listener(event),
  };
});

vi.mock("@earendil-works/pi-coding-agent", () => ({
  SessionManager: { inMemory: vi.fn(() => ({})) },
  DefaultResourceLoader: class {
    constructor(public options: unknown) {
      sdk.loaders.push(this);
    }
    reload = vi.fn(async () => {});
    getExtensions = () => ({ errors: [] });
  },
  createAgentSession: sdk.create,
}));

beforeEach(() => {
  vi.clearAllMocks();
  sdk.session.prompt.mockReset().mockResolvedValue(undefined);
  sdk.loaders.length = 0;
});

it("rejects an already aborted run", async () => {
  const signal = AbortSignal.abort();
  await expect(runSparkWorker({ mode: "triage", prompt: "", tools: [], signal })).rejects.toThrow();
});

it("uses a fresh restricted session and disposes it", async () => {
  await runSparkWorker({
    mode: "triage",
    prompt: "test",
    tools: [],
    signal: new AbortController().signal,
  });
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
  await runSparkWorker({
    mode: "explore",
    prompt: "test",
    tools: [],
    signal: new AbortController().signal,
  });
  const factory = sdk.loaders[0].options.extensionFactories[0];
  let guard: (event: any) => any = () => {};
  factory({
    on: (_event: string, handler: typeof guard) => {
      guard = handler;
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
  const input = { url: "https://example.com" };
  expect(guard({ toolName: "fetch_content", input })).toBeUndefined();
  expect(input).toMatchObject({ mode: "raw", redirects: "same-origin" });
});

it("disposes after a prompt failure", async () => {
  sdk.session.prompt.mockRejectedValueOnce(new Error("failed"));
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: new AbortController().signal }),
  ).rejects.toThrow("failed");
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("fails closed if the web extension did not register fetch", async () => {
  sdk.session.getActiveToolNames.mockReturnValueOnce([]);
  await expect(
    runSparkWorker({
      mode: "explore",
      prompt: "",
      tools: [],
      signal: new AbortController().signal,
    }),
  ).rejects.toThrow("Web fetch is unavailable");
  expect(sdk.session.prompt).not.toHaveBeenCalled();
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("aborts and disposes when the caller aborts", async () => {
  const controller = new AbortController();
  sdk.session.prompt.mockImplementationOnce(async () => controller.abort());
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: controller.signal }),
  ).rejects.toThrow();
  expect(sdk.session.abort).toHaveBeenCalledOnce();
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("aborts at the turn limit", async () => {
  sdk.session.prompt.mockImplementationOnce(async () => {
    for (let i = 0; i < 20; i++) sdk.emit({ type: "turn_end" });
  });
  await expect(
    runSparkWorker({ mode: "triage", prompt: "", tools: [], signal: new AbortController().signal }),
  ).rejects.toThrow("limit");
  expect(sdk.session.abort).toHaveBeenCalled();
  expect(sdk.session.dispose).toHaveBeenCalledOnce();
});

it("aborts and disposes on timeout", async () => {
  vi.useFakeTimers();
  try {
    sdk.session.prompt.mockImplementationOnce(async () => {
      await vi.advanceTimersByTimeAsync(120_000);
    });
    await expect(
      runSparkWorker({
        mode: "triage",
        prompt: "",
        tools: [],
        signal: new AbortController().signal,
      }),
    ).rejects.toThrow("limit");
    expect(sdk.session.abort).toHaveBeenCalled();
    expect(sdk.session.dispose).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

it("finishes after timeout even if the prompt does not settle", async () => {
  vi.useFakeTimers();
  try {
    sdk.session.prompt.mockImplementationOnce(() => new Promise(() => {}));
    const result = runSparkWorker({
      mode: "triage",
      prompt: "",
      tools: [],
      signal: new AbortController().signal,
    });
    const assertion = expect(result).rejects.toThrow("limit");
    await vi.advanceTimersByTimeAsync(120_000);
    await assertion;
    expect(sdk.session.dispose).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

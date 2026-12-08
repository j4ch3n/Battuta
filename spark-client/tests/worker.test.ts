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
  sdk.reload.mockReset().mockResolvedValue(undefined);
  sdk.create.mockReset().mockResolvedValue({ session: sdk.session });
  sdk.session.extensionRunner.emit.mockReset().mockResolvedValue(undefined);
  sdk.session.abort.mockReset().mockResolvedValue(undefined);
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
  await runSparkWorker({
    mode: "explore",
    prompt: "",
    tools: [],
    signal: new AbortController().signal,
    onFetchedUrl,
  });
  const hooks: Record<string, Hook> = {};
  loader(0).options.extensionFactories[0]({
    on: (name: string, handler: Hook) => {
      hooks[name] = handler;
    },
  });
  const fetch = (url: string, isError: boolean) => {
    const event = { toolName: "fetch_content", input: { url }, isError };
    if (!hooks.tool_call(event)?.block) hooks.tool_result(event);
  };
  fetch("https://example.com/page", false);
  fetch("https://example.com/failure", true);
  fetch("https://user:password@example.com", false);
  hooks.tool_result({ toolName: "other", input: { url: "https://example.com" }, isError: false });
  expect(onFetchedUrl).toHaveBeenCalledExactlyOnceWith("https://example.com/page");

  await runSparkWorker({
    mode: "triage",
    prompt: "",
    tools: [],
    signal: new AbortController().signal,
    onFetchedUrl,
  });
  expect(loader(1).options.extensionFactories).toEqual([]);
  expect(onFetchedUrl).toHaveBeenCalledTimes(1);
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

it("aborts at the turn limit", async () => {
  sdk.session.prompt.mockImplementationOnce(() => {
    for (let i = 0; i < 20; i++) sdk.emit({ type: "turn_end" });
    return Promise.resolve();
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
    await vi.advanceTimersByTimeAsync(0);
    expect(sdk.session.dispose).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

it("finishes after timeout even if the prompt does not settle", async () => {
  vi.useFakeTimers();
  try {
    let finish!: () => void;
    let finishAbort!: () => void;
    sdk.session.prompt.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    sdk.session.abort.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishAbort = resolve;
        }),
    );
    const result = runSparkWorker({
      mode: "triage",
      prompt: "",
      tools: [],
      signal: new AbortController().signal,
    });
    const assertion = expect(result).rejects.toThrow("limit");
    await vi.advanceTimersByTimeAsync(120_000);
    await assertion;
    await expect(
      runSparkWorker({
        mode: "triage",
        prompt: "",
        tools: [],
        signal: new AbortController().signal,
      }),
    ).rejects.toThrow("running");
    expect(sdk.session.dispose).not.toHaveBeenCalled();
    finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(sdk.session.dispose).not.toHaveBeenCalled();
    finishAbort();
    await vi.advanceTimersByTimeAsync(0);
    expect(sdk.session.dispose).toHaveBeenCalledOnce();
    await expect(
      runSparkWorker({
        mode: "triage",
        prompt: "",
        tools: [],
        signal: new AbortController().signal,
      }),
    ).resolves.toBeUndefined();
  } finally {
    vi.useRealTimers();
  }
});

it.each(["reload", "create"] as const)(
  "cancels while %s is pending and retains the slot",
  async (phase) => {
    let finish!: () => void;
    if (phase === "reload")
      sdk.reload.mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finish = resolve;
          }),
      );
    else
      sdk.create.mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finish = () => resolve({ session: sdk.session });
          }),
      );
    const controller = new AbortController();
    const run = runSparkWorker({
      mode: "triage",
      prompt: "",
      tools: [],
      signal: controller.signal,
    });
    await vi.waitFor(() => expect(finish).toBeTypeOf("function"));
    controller.abort();
    await expect(run).rejects.toThrow();
    await expect(
      runSparkWorker({
        mode: "triage",
        prompt: "",
        tools: [],
        signal: new AbortController().signal,
      }),
    ).rejects.toThrow("running");
    finish();
    await new Promise(setImmediate);
    if (phase === "reload") expect(sdk.create).not.toHaveBeenCalled();
    else expect(sdk.session.dispose).toHaveBeenCalledOnce();
    await expect(
      runSparkWorker({
        mode: "triage",
        prompt: "",
        tools: [],
        signal: new AbortController().signal,
      }),
    ).resolves.toBeUndefined();
  },
);

it("times out during stalled initialization", async () => {
  vi.useFakeTimers();
  try {
    let finish!: () => void;
    sdk.reload.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const run = runSparkWorker({
      mode: "triage",
      prompt: "",
      tools: [],
      signal: new AbortController().signal,
    });
    const assertion = expect(run).rejects.toThrow("limit");
    await vi.advanceTimersByTimeAsync(120_000);
    await assertion;
    expect(sdk.create).not.toHaveBeenCalled();
    finish();
    await vi.advanceTimersByTimeAsync(0);
  } finally {
    vi.useRealTimers();
  }
});

it("times out during stalled shutdown and retains the slot", async () => {
  vi.useFakeTimers();
  try {
    let finish!: () => void;
    sdk.session.extensionRunner.emit.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const run = runSparkWorker({
      mode: "triage",
      prompt: "",
      tools: [],
      signal: new AbortController().signal,
    });
    const assertion = expect(run).rejects.toThrow("limit");
    await vi.advanceTimersByTimeAsync(120_000);
    await assertion;
    await expect(
      runSparkWorker({
        mode: "triage",
        prompt: "",
        tools: [],
        signal: new AbortController().signal,
      }),
    ).rejects.toThrow("running");
    finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(sdk.session.dispose).toHaveBeenCalledOnce();
    await expect(
      runSparkWorker({
        mode: "triage",
        prompt: "",
        tools: [],
        signal: new AbortController().signal,
      }),
    ).resolves.toBeUndefined();
  } finally {
    vi.useRealTimers();
  }
});

it("retains the slot until an abort started during shutdown finishes", async () => {
  vi.useFakeTimers();
  try {
    let finishShutdown!: () => void;
    let finishAbort!: () => void;
    sdk.session.extensionRunner.emit.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishShutdown = resolve;
        }),
    );
    sdk.session.abort.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishAbort = resolve;
        }),
    );
    const input = {
      mode: "triage" as const,
      prompt: "",
      tools: [],
      signal: new AbortController().signal,
    };
    const run = runSparkWorker(input);
    const result = expect(run).rejects.toThrow("limit");
    await vi.advanceTimersByTimeAsync(120_000);
    await result;
    finishShutdown();
    await vi.advanceTimersByTimeAsync(0);
    expect(sdk.session.dispose).not.toHaveBeenCalled();
    await expect(runSparkWorker(input)).rejects.toThrow("running");
    finishAbort();
    await vi.advanceTimersByTimeAsync(0);
    expect(sdk.session.dispose).toHaveBeenCalledOnce();
    await expect(runSparkWorker(input)).resolves.toBeUndefined();
  } finally {
    vi.useRealTimers();
  }
});

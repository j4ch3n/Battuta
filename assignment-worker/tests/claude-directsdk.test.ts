import { promises as fs } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import {
  PINNED_VERSION,
  PROVIDER_ID,
  configuredInactivityTimeoutMs,
  directSdkCalls,
  fencedSessions,
  loadDirectSdk,
  registerClaudeInactivity,
  type DirectSdkModules,
  type ManagedSessionLike,
  type SessionRegistryLike,
} from "../claude-directsdk.ts";
import {
  INTERRUPT_WINDOW_MS,
  UPSTREAM_INTERRUPT_GRACE_MS,
  backstopTimeoutMs,
  type EventStreamLike,
  type Message,
} from "../claude-inactivity.ts";
import { FakeStream } from "./fake-stream.ts";

const model = { id: "claude-haiku-5-5", api: PROVIDER_ID, provider: PROVIDER_ID };

/** The package's SessionRegistry: drop removes the entry and closes its process. */
class Registry implements SessionRegistryLike {
  entries = new Map<string, ManagedSessionLike>();
  get = (key: string) => this.entries.get(key);
  set = (key: string, managed: ManagedSessionLike) => {
    this.entries.set(key, managed);
  };
  drop = (key: string) => {
    this.entries.get(key)?.session.close();
    this.entries.delete(key);
  };
  closeAll = () => {
    for (const key of [...this.entries.keys()]) this.drop(key);
  };
}

function session(): ManagedSessionLike & { session: { ended: boolean; close: () => void } } {
  const live = {
    ended: false,
    close: vi.fn(() => {
      live.ended = true;
    }),
  };
  return { session: live };
}

function fakeModules(shared = new Registry()) {
  const stream = vi.fn(
    (_model: unknown, _context: unknown, _options: unknown, _deps: Record<string, unknown>) =>
      new FakeStream() as EventStreamLike,
  );
  const modules: DirectSdkModules = {
    createProvider: (() => ({
      id: PROVIDER_ID,
      name: "Claude DirectSDK",
      auth: {},
      getModels: () => [],
      streamSimple: () => {
        throw new Error("the unwrapped package stream must not be used");
      },
    })) as unknown as DirectSdkModules["createProvider"],
    stream,
    defaultDeps: { cwd: () => "/work", sessions: "the package's own registry" },
    createRegistry: () => shared,
    createStream: () => new FakeStream(),
  };
  return { modules, stream, shared };
}

afterEach(() => {
  vi.useRealTimers();
});

test("a fenced view no longer reads, replaces, or drops shared sessions, and closes a late session", () => {
  const shared = new Registry();
  const live = session();
  shared.set("s1", live);
  const { view, fence } = fencedSessions(shared);
  expect(view.get("s1")).toBe(live);
  fence();
  expect(view.get("s1")).toBeUndefined();
  view.drop("s1");
  view.closeAll();
  expect(shared.get("s1")).toBe(live);
  expect(live.session.close).not.toHaveBeenCalled();
  const late = session();
  view.set("s1", late);
  expect(late.session.close).toHaveBeenCalledTimes(1);
  expect(shared.get("s1")).toBe(live);
});

test("each call runs the package's stream with its own fenced view of the shared sessions", () => {
  const { modules, stream, shared } = fakeModules();
  const onActivity = vi.fn();
  const start = directSdkCalls(modules, shared);
  const options = { sessionId: "s1", timeoutMs: 480_000, signal: new AbortController().signal };
  const call = start(model, { messages: [] }, options, onActivity);
  expect(stream).toHaveBeenCalledTimes(1);
  const [, , passed, deps] = stream.mock.calls[0];
  expect(passed).toBe(options);
  expect(deps.cwd).toBe(modules.defaultDeps.cwd);
  const view = deps.sessions as SessionRegistryLike;
  const live = session();
  view.set("s1", live);
  expect(shared.get("s1")).toBe(live);
  // Activity is reported synchronously as the package pushes, before it arms its own deadline.
  call.stream.push({ type: "start" });
  expect(onActivity).toHaveBeenCalledTimes(1);
  call.terminate();
  expect(live.session.close).toHaveBeenCalledTimes(1);
  expect(shared.get("s1")).toBeUndefined();
  // The abandoned call can no longer touch a recovery attempt's session.
  const fresh = session();
  shared.set("s1", fresh);
  view.drop("s1");
  expect(shared.get("s1")).toBe(fresh);
  expect(fresh.session.close).not.toHaveBeenCalled();
});

test("the interrupt outcome is true only while the interrupted session is still live", async () => {
  const { modules, shared } = fakeModules();
  const start = directSdkCalls(modules, shared);
  const signal = new AbortController().signal;
  const kept = session();
  let release!: () => void;
  kept.ready = new Promise<void>((resolve) => (release = resolve));
  shared.set("s1", kept);
  const call = start(model, {}, { sessionId: "s1", signal }, () => {});
  const outcome = call.interruptOutcome();
  release();
  expect(await outcome).toBe(true);
  shared.drop("s1");
  expect(await call.interruptOutcome()).toBe(false);
  shared.set("s1", session());
  shared.get("s1")!.session.close();
  expect(await call.interruptOutcome()).toBe(false);
});

function fakePi() {
  const handlers = new Map<string, Array<(...args: unknown[]) => unknown>>();
  const registerProvider = vi.fn();
  const pi = {
    on: (name: string, handler: (...args: unknown[]) => unknown) =>
      handlers.set(name, [...(handlers.get(name) ?? []), handler]),
    registerProvider,
  } as unknown as ExtensionAPI;
  const emit = async (name: string) => {
    for (const handler of handlers.get(name) ?? []) await handler({}, {});
  };
  return { pi, registerProvider, emit, handlers };
}

test("session start registers the package's provider again with the wrapped stream and 8-minute limit", async () => {
  const { modules, stream, shared } = fakeModules();
  const { pi, registerProvider, emit } = fakePi();
  const load = vi.fn(() => Promise.resolve(modules));
  const readSettings = vi.fn(() => Promise.resolve(undefined));
  expect(
    await registerClaudeInactivity(pi, { profileDir: "/profile/.pi", load, readSettings }),
  ).toBe(true);
  expect(readSettings).toHaveBeenCalledWith("/profile/.pi/settings.json");
  expect(load).toHaveBeenCalledWith("/profile/.pi");
  // Not during loading: pi applies the package's own queued registration first.
  expect(registerProvider).not.toHaveBeenCalled();
  await emit("session_start");
  expect(registerProvider).toHaveBeenCalledTimes(1);
  const provider = registerProvider.mock.calls[0][0] as {
    id: string;
    getModels: unknown;
    streamSimple: (m: unknown, c: unknown, o: unknown) => EventStreamLike;
    stream: unknown;
  };
  expect(provider.id).toBe(PROVIDER_ID);
  expect(provider.stream).toBe(provider.streamSimple);
  const outer = provider.streamSimple(model, { messages: [] }, { sessionId: "s1" });
  const [, , options, deps] = stream.mock.calls[0] as [
    unknown,
    unknown,
    { timeoutMs: number },
    { sessions: unknown },
  ];
  // The wrapper clock is 480000 ms (stall behaviour is covered below); the package only gets the later backstop.
  expect(options.timeoutMs).toBe(backstopTimeoutMs(480_000));
  expect(options.timeoutMs).toBeGreaterThan(480_000 + INTERRUPT_WINDOW_MS);
  expect(deps.sessions).not.toBe(modules.defaultDeps.sessions);
  const inner = stream.mock.results[0].value as FakeStream;
  const done: Message = { stopReason: "stop" };
  inner.push({ type: "done", reason: "stop", message: done });
  inner.end(done);
  expect((await outer.result()).stopReason).toBe("stop");
  // A replaced session re-registers the same provider; shutdown closes every Claude process.
  await emit("session_start");
  expect(registerProvider.mock.calls[1][0]).toBe(provider);
  const live = session();
  shared.set("s1", live);
  await emit("session_shutdown");
  expect(live.session.close).toHaveBeenCalledTimes(1);
});

test("the configured limit from the profile settings reaches the package", async () => {
  const { modules, stream } = fakeModules();
  const { pi, registerProvider, emit } = fakePi();
  await registerClaudeInactivity(pi, {
    profileDir: "/p",
    readSettings: () =>
      Promise.resolve(JSON.stringify({ battutaClaudeInactivity: { timeoutMs: 90_000 } })),
    load: () => Promise.resolve(modules),
  });
  await emit("session_start");
  const provider = registerProvider.mock.calls[0][0] as {
    streamSimple: (m: unknown, c: unknown, o: unknown) => EventStreamLike;
  };
  provider.streamSimple(model, { messages: [] }, {});
  expect((stream.mock.calls[0][2] as { timeoutMs: number }).timeoutMs).toBe(
    backstopTimeoutMs(90_000),
  );
});

test("an invalid configured limit stops the worker from loading", async () => {
  const { pi } = fakePi();
  await expect(
    registerClaudeInactivity(pi, {
      profileDir: "/p",
      readSettings: () =>
        Promise.resolve(JSON.stringify({ battutaClaudeInactivity: { timeoutMs: 0 } })),
    }),
  ).rejects.toThrow("battutaClaudeInactivity.timeoutMs");
});

describe("the limit from the profile settings file", () => {
  let dir: string;
  let path: string;
  beforeEach(async () => {
    dir = await fs.mkdtemp(join(tmpdir(), "claude-inactivity-settings-"));
    path = join(dir, "settings.json");
  });
  afterEach(async () => {
    await fs.rm(dir, { recursive: true, force: true });
  });

  test.each([
    ["no settings file", undefined],
    ["no battutaClaudeInactivity", { packages: [] }],
    ["battutaClaudeInactivity without timeoutMs", { battutaClaudeInactivity: {} }],
  ])("%s means the 8-minute default", async (_name, settings) => {
    if (settings !== undefined) await fs.writeFile(path, JSON.stringify(settings));
    expect(await configuredInactivityTimeoutMs(path)).toBe(480_000);
  });

  test("a configured timeoutMs is used", async () => {
    await fs.writeFile(path, JSON.stringify({ battutaClaudeInactivity: { timeoutMs: 90_000 } }));
    expect(await configuredInactivityTimeoutMs(path)).toBe(90_000);
  });

  test("malformed JSON is refused, naming the file", async () => {
    await fs.writeFile(path, "{not json");
    await expect(configuredInactivityTimeoutMs(path)).rejects.toThrow(path);
  });

  test.each([0, "600000", 1.5, null])("an invalid timeoutMs %j is refused", async (value) => {
    await fs.writeFile(path, JSON.stringify({ battutaClaudeInactivity: { timeoutMs: value } }));
    await expect(configuredInactivityTimeoutMs(path)).rejects.toThrow(
      "battutaClaudeInactivity.timeoutMs",
    );
  });

  test("registration with no settings file passes the 8-minute backstop to the package", async () => {
    const { modules, stream } = fakeModules();
    const { pi, registerProvider, emit } = fakePi();
    expect(
      await registerClaudeInactivity(pi, { profileDir: dir, load: () => Promise.resolve(modules) }),
    ).toBe(true);
    await emit("session_start");
    const provider = registerProvider.mock.calls[0][0] as {
      streamSimple: (m: unknown, c: unknown, o: unknown) => EventStreamLike;
    };
    provider.streamSimple(model, { messages: [] }, {});
    expect((stream.mock.calls[0][2] as { timeoutMs: number }).timeoutMs).toBe(
      backstopTimeoutMs(480_000),
    );
  });

  test(
    "real timers: the settings file value drives the wrapper clock",
    { timeout: 15_000 },
    async () => {
      await fs.writeFile(path, JSON.stringify({ battutaClaudeInactivity: { timeoutMs: 200 } }));
      const { modules, stream } = fakeModules();
      const { pi, registerProvider, emit } = fakePi();
      expect(
        await registerClaudeInactivity(pi, {
          profileDir: dir,
          log: () => {},
          load: () => Promise.resolve(modules),
        }),
      ).toBe(true);
      await emit("session_start");
      const provider = registerProvider.mock.calls[0][0] as {
        streamSimple: (m: unknown, c: unknown, o: unknown) => EventStreamLike;
      };
      const started = Date.now();
      // The package's stream never emits.
      const result = await provider
        .streamSimple(model, { messages: [] }, { sessionId: "s1" })
        .result();
      expect(result.errorMessage).toContain("no progress for 0.2s (inactivity limit)");
      expect((stream.mock.calls[0][2] as { timeoutMs: number }).timeoutMs).toBe(
        backstopTimeoutMs(200),
      );
      expect(Date.now() - started).toBeLessThan(10_000);
      await emit("session_shutdown");
    },
  );
});

test("a package that cannot be loaded logs at error level and leaves the package's provider in place", async () => {
  const { pi, registerProvider, handlers } = fakePi();
  const log = vi.fn();
  const result = await registerClaudeInactivity(pi, {
    profileDir: "/missing/.pi",
    log,
    load: () => Promise.reject(new Error("ENOENT")),
  });
  expect(result).toBe(false);
  expect(log).toHaveBeenCalledWith(
    "The Claude inactivity timeout is NOT active: pi-claude-directsdk could not be loaded from /missing/.pi/npm/node_modules/pi-claude-directsdk (ENOENT).",
  );
  expect(handlers.size).toBe(0);
  expect(registerProvider).not.toHaveBeenCalled();
});

test("only the pinned package version is loaded", async () => {
  const profile = await fs.mkdtemp(join(tmpdir(), "directsdk-"));
  try {
    const root = join(profile, "npm", "node_modules", "pi-claude-directsdk");
    await fs.mkdir(root, { recursive: true });
    await fs.writeFile(join(root, "package.json"), JSON.stringify({ version: "1.0.3" }));
    await expect(loadDirectSdk(profile)).rejects.toThrow(
      `pi-claude-directsdk 1.0.3 is installed, but the wrapper is verified against ${PINNED_VERSION}`,
    );
  } finally {
    await fs.rm(profile, { recursive: true, force: true });
  }
});

/**
 * Contract test against the real package code, with a fake Claude Agent SDK runtime: no Claude Code process and no
 * API call. Opt in with PI_CLAUDE_DIRECTSDK_PROFILE=<dir>, where <dir>/npm/node_modules/pi-claude-directsdk is a
 * disposable copy of pi-claude-directsdk@1.0.2 with its dependencies. Never point it at a live bot profile.
 */
const profile = process.env.PI_CLAUDE_DIRECTSDK_PROFILE;
describe.skipIf(!profile)("pi-claude-directsdk@1.0.2 contract", () => {
  type Mode = "ack" | "nack";
  function fakeRuntime(modes: Mode[]) {
    const queries: Array<{
      options: Record<string, unknown>;
      closed: boolean;
      interrupts: number;
    }> = [];
    const runtime = {
      tools: {
        create: () => ({ setRequestHandler() {} }),
        listToolsSchema: {},
        callToolSchema: {},
      },
      toolServerConfig: (name: string, instance: unknown) => ({ type: "sdk", name, instance }),
      query: ({ options }: { options: Record<string, unknown> }) => {
        const mode = modes[queries.length] ?? "nack";
        const record = { options, closed: false, interrupts: 0 };
        queries.push(record);
        const frames: unknown[] = [];
        let waiter: ((value: IteratorResult<unknown>) => void) | undefined;
        const finish = () => {
          record.closed = true;
          waiter?.({ value: undefined, done: true });
          waiter = undefined;
        };
        return {
          [Symbol.asyncIterator]: () => ({
            next: () =>
              frames.length
                ? Promise.resolve({ value: frames.shift(), done: false })
                : record.closed
                  ? Promise.resolve({ value: undefined, done: true })
                  : new Promise<IteratorResult<unknown>>((resolve) => (waiter = resolve)),
            return: () => {
              finish();
              return Promise.resolve({ value: undefined, done: true });
            },
          }),
          interrupt: () => {
            record.interrupts++;
            if (mode === "nack") return new Promise<void>(() => {});
            // Claude Code ends the interrupted turn with a result frame and keeps the process.
            const result = { type: "result", subtype: "error_during_execution" };
            if (waiter) {
              waiter({ value: result, done: false });
              waiter = undefined;
            } else frames.push(result);
            return Promise.resolve();
          },
          close: finish,
          applyFlagSettings: () => Promise.resolve(),
        };
      },
    };
    return { runtime, queries };
  }

  /** `realLimitMs`: run on real timers with that inactivity limit instead of fake timers and the default. */
  async function wrapped(modes: Mode[], realLimitMs?: number) {
    const real = await loadDirectSdk(profile!);
    const { runtime, queries } = fakeRuntime(modes);
    const modules: DirectSdkModules = {
      ...real,
      defaultDeps: {
        ...real.defaultDeps,
        loadRuntime: () => Promise.resolve(runtime),
        resolveCli: () => ["/nonexistent/claude"],
        cwd: () => tmpdir(),
      },
    };
    const { pi, registerProvider, emit } = fakePi();
    await registerClaudeInactivity(pi, {
      profileDir: profile!,
      readSettings: () =>
        Promise.resolve(
          realLimitMs
            ? JSON.stringify({ battutaClaudeInactivity: { timeoutMs: realLimitMs } })
            : undefined,
        ),
      load: () => Promise.resolve(modules),
    });
    await emit("session_start");
    const provider = registerProvider.mock.calls[0][0] as {
      streamSimple: (m: unknown, c: unknown, o: unknown) => EventStreamLike;
    };
    if (!realLimitMs) vi.useFakeTimers();
    const call = (content: string, signal?: AbortSignal) =>
      provider.streamSimple(
        { ...model, contextWindow: 200_000, maxTokens: 64_000 },
        { messages: [{ role: "user", content, timestamp: 0 }] },
        {
          sessionId: "contract",
          signal,
          // Disables the package's log file and its subscription-conflict refusal.
          env: { CLAUDE_DIRECTSDK_LOG: "", ANTHROPIC_API_KEY: "", ANTHROPIC_AUTH_TOKEN: "" },
        },
      );
    const external = new AbortController();
    const outer = call("hi", external.signal);
    return { outer, queries, emit, call, external };
  }

  test("a call after an external abort waits until the package has settled the interrupted turn", async () => {
    // "nack": the interrupt is never acknowledged, so the package closes the session after its 3 s grace.
    const { outer, queries, emit, call, external } = await wrapped(["nack"]);
    await vi.advanceTimersByTimeAsync(10);
    expect(queries).toHaveLength(1);
    external.abort();
    expect((await outer.result()).stopReason).toBe("aborted");
    let settled = false;
    void call("again")
      .result()
      .then(() => (settled = true));
    // Until managed.ready settles, the next call neither reuses the interrupted session nor opens a new one.
    await vi.advanceTimersByTimeAsync(UPSTREAM_INTERRUPT_GRACE_MS - 10);
    expect(queries).toHaveLength(1);
    expect(queries[0].closed).toBe(false);
    expect(settled).toBe(false);
    await vi.advanceTimersByTimeAsync(20);
    // Then the dropped session is closed and the next call runs in a fresh process.
    expect(queries[0].closed).toBe(true);
    expect(queries).toHaveLength(2);
    expect(settled).toBe(false);
    await emit("session_shutdown");
  });

  test("an acknowledged interrupt keeps the Claude process and fails the step with a timeout", async () => {
    const { outer, queries, emit } = await wrapped(["ack"]);
    await vi.advanceTimersByTimeAsync(480_000 + INTERRUPT_WINDOW_MS);
    const result = await outer.result();
    expect(result.errorMessage).toBe(
      "Claude stalled: no progress for 480s (inactivity limit); the turn was interrupted and the Claude session kept",
    );
    expect(queries).toHaveLength(1);
    expect(queries[0].interrupts).toBe(1);
    expect(queries[0].closed).toBe(false);
    await emit("session_shutdown");
    expect(queries[0].closed).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  test("an unacknowledged interrupt closes the process, one fresh process is tried, and a second stall fails", async () => {
    const { outer, queries } = await wrapped(["nack", "nack"]);
    await vi.advanceTimersByTimeAsync(480_000 + INTERRUPT_WINDOW_MS);
    expect(queries).toHaveLength(2);
    expect(queries[0].closed).toBe(true);
    await vi.advanceTimersByTimeAsync(480_000 + INTERRUPT_WINDOW_MS);
    const result = await outer.result();
    expect(result.errorMessage).toContain("Claude stalled twice (second stall)");
    expect(queries).toHaveLength(2);
    expect(queries[1].closed).toBe(true);
    // The fresh process has the same tool set and permission mode: native tools stay disabled.
    for (const { options } of queries) {
      expect(options.tools).toEqual([]);
      expect(options.permissionMode).toBe("dontAsk");
    }
    expect(queries[1].options.allowedTools).toEqual(queries[0].options.allowedTools);
    expect(vi.getTimerCount()).toBe(0);
  });

  // The same ordering on real timers: a short limit, the real 3.5 s interrupt window and the package's real 3 s grace.
  test(
    "real timers: an acknowledged interrupt keeps the process",
    { timeout: 20_000 },
    async () => {
      const { outer, queries, emit } = await wrapped(["ack"], 200);
      const result = await outer.result();
      expect(result.errorMessage).toBe(
        "Claude stalled: no progress for 0.2s (inactivity limit); the turn was interrupted and the Claude session kept",
      );
      expect(queries).toHaveLength(1);
      expect(queries[0].interrupts).toBe(1);
      expect(queries[0].closed).toBe(false);
      await emit("session_shutdown");
    },
  );

  test(
    "real timers: unacknowledged interrupts respawn once, then fail on the second stall",
    { timeout: 30_000 },
    async () => {
      const { outer, queries } = await wrapped(["nack", "nack"], 200);
      const result = await outer.result();
      expect(result.errorMessage).toContain("Claude stalled twice (second stall)");
      expect(queries).toHaveLength(2);
      expect(queries.every((query) => query.closed && query.interrupts === 1)).toBe(true);
    },
  );
});

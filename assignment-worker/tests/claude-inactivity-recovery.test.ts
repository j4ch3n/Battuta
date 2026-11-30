import { afterEach, expect, test, vi } from "vitest";
import {
  directSdkCalls,
  type DirectSdkModules,
  type ManagedSessionLike,
  type SessionRegistryLike,
} from "../claude-directsdk.ts";
import {
  withInactivityTimeout,
  type CallOptions,
  type InnerCall,
  type Message,
  type StreamEvent,
} from "../claude-inactivity.ts";
import { FakeStream } from "./fake-stream.ts";

const model = { id: "claude-haiku-5-5", api: "claude-directsdk", provider: "claude-directsdk" };
const LIMIT = 1_000;
const WINDOW = 300;
/** @earendil-works/pi-ai dist/utils/retry.js retryable patterns. */
const RETRYABLE = /timed? out|timeout|terminated|socket|ECONN/i;

const message = (stopReason: string, extra: Partial<Message> = {}): Message => ({
  role: "assistant",
  content: [],
  ...model,
  model: model.id,
  stopReason,
  ...extra,
});

interface Behaviour {
  /** The package's backstop error ends the call instead of the wrapper clock. */
  backstop?: boolean;
  /** Whether the closed call's session ever reports its end. */
  exits?: boolean;
  /** terminate() throws. */
  throws?: boolean;
  /** Answer the interrupt by ending the call as aborted, unacknowledged. */
  nack?: boolean;
  run?: (stream: FakeStream, activity: () => void) => void;
}

function harness(behaviours: Behaviour[], exitWaitMs?: number) {
  const calls: { options: CallOptions; stream: FakeStream; terminated: number; aborts: number }[] =
    [];
  const start = (
    _m: typeof model,
    _c: unknown,
    options: CallOptions,
    activity: () => void,
  ): InnerCall => {
    const b = behaviours[calls.length] ?? {};
    const stream = new FakeStream();
    const record = { options, stream, terminated: 0, aborts: 0 };
    calls.push(record);
    const endWith = (end: Message) => {
      stream.push({ type: "error", reason: end.stopReason, error: end });
      stream.end(end);
    };
    options.signal!.addEventListener("abort", () => {
      record.aborts++;
      if (b.nack) setTimeout(() => endWith(message("aborted")), 10);
    });
    if (b.backstop)
      setTimeout(
        () =>
          endWith(
            message("error", {
              errorMessage: "Claude request timed out: no output from Claude Code within 1000ms",
            }),
          ),
        LIMIT - 1,
      );
    b.run?.(stream, activity);
    return {
      stream,
      interruptOutcome: () => Promise.resolve(false),
      terminate: () => {
        record.terminated++;
        if (b.throws) throw new Error("close failed");
        if (!stream.done) endWith(message("aborted"));
      },
      exited: () => (b.exits === false ? new Promise<void>(() => {}) : Promise.resolve()),
    };
  };
  const log = vi.fn();
  const stream = withInactivityTimeout({
    timeoutMs: LIMIT,
    interruptWindowMs: WINDOW,
    ...(exitWaitMs === undefined ? {} : { exitWaitMs }),
    start,
    createStream: () => new FakeStream(),
    log,
  });
  return { calls, stream, log };
}

function drain(
  outer: FakeStream | ReturnType<ReturnType<typeof harness>["stream"]>,
): StreamEvent[] {
  const seen: StreamEvent[] = [];
  void (async () => {
    for await (const event of outer) seen.push(event);
  })();
  return seen;
}

afterEach(() => {
  vi.useRealTimers();
});

test("a package backstop firing first takes the stall path: one interrupt attempt, then one bounded respawn", async () => {
  vi.useFakeTimers();
  const { calls, stream } = harness([{ backstop: true }, { backstop: true }]);
  const outer = stream(model, {});
  await vi.advanceTimersByTimeAsync(LIMIT + WINDOW);
  expect(calls).toHaveLength(2);
  expect(calls[0].aborts).toBe(1);
  expect(calls[0].terminated).toBe(1);
  await vi.advanceTimersByTimeAsync(LIMIT + WINDOW);
  const result = await outer.result();
  expect(calls).toHaveLength(2);
  expect(result.errorMessage).toContain("Claude stalled twice (second stall)");
  expect(result.errorMessage).not.toMatch(RETRYABLE);
});

test.each([
  ["fake", true],
  ["real", false],
])(
  "%s timers: a closed process that reports its end is replaced by one fresh process",
  async (_name, fake) => {
    if (fake) vi.useFakeTimers();
    const { calls, stream } = harness(
      [
        { nack: true, exits: true },
        {
          run: (s) =>
            setTimeout(() => {
              const done = message("stop", { content: [{ type: "text", text: "second" }] });
              s.push({ type: "done", reason: "stop", message: done });
              s.end(done);
            }, 5),
        },
      ],
      200,
    );
    const outer = stream(model, {});
    if (fake) await vi.advanceTimersByTimeAsync(LIMIT + WINDOW + 50);
    const result = await outer.result();
    expect(calls).toHaveLength(2);
    expect(result.stopReason).toBe("stop");
  },
);

test.each([
  ["fake", true],
  ["real", false],
])(
  "%s timers: a closed process that never reports its end fails the step without a respawn",
  async (_name, fake) => {
    if (fake) vi.useFakeTimers();
    const { calls, stream } = harness([{ nack: true, exits: false }], 200);
    const outer = stream(model, {});
    if (fake) await vi.advanceTimersByTimeAsync(LIMIT + WINDOW + 200);
    const result = await outer.result();
    expect(calls).toHaveLength(1);
    expect(result.errorMessage).toContain("Claude process did not exit");
    expect(result.errorMessage).not.toMatch(RETRYABLE);
  },
);

test("a terminate() that throws still settles the attempt and ends the outer stream", async () => {
  vi.useFakeTimers();
  const { calls, stream, log } = harness([{ throws: true, nack: false }, { throws: true }]);
  const outer = stream(model, {});
  await vi.advanceTimersByTimeAsync(2 * (LIMIT + WINDOW));
  const result = await outer.result();
  expect(calls).toHaveLength(2);
  expect(result.stopReason).toBe("error");
  expect(log).toHaveBeenCalledWith(expect.stringContaining("close failed"));
});

test("an error after a completed tool call stores no orphan toolCall block", async () => {
  vi.useFakeTimers();
  const partial = message("toolUse", {
    content: [
      { type: "text", text: "let me look" },
      { type: "toolCall", id: "t1", name: "read", arguments: {} },
    ],
  });
  const { calls, stream } = harness([
    {
      run: (s, activity) => (
        activity(),
        s.push({ type: "start", partial }),
        s.push({ type: "toolcall_end", partial })
      ),
    },
  ]);
  const outer = stream(model, {});
  await vi.advanceTimersByTimeAsync(LIMIT + WINDOW);
  const result = await outer.result();
  expect(calls).toHaveLength(1);
  expect(result.content).toEqual([{ type: "text", text: "let me look" }]);
});

test("after a respawn the final done message carries attempt 2's content only", async () => {
  vi.useFakeTimers();
  const first = message("pending", { content: [{ type: "text", text: "first" }] });
  const second = message("stop", { content: [{ type: "text", text: "second" }] });
  const { stream } = harness([
    {
      nack: true,
      run: (s) => (
        s.push({ type: "start", partial: first }),
        s.push({ type: "text_delta", partial: first })
      ),
    },
    {
      run: (s) =>
        setTimeout(() => {
          s.push({ type: "start", partial: second });
          s.push({ type: "done", reason: "stop", message: second });
          s.end(second);
        }, 5),
    },
  ]);
  const outer = stream(model, {});
  const seen = drain(outer);
  await vi.advanceTimersByTimeAsync(LIMIT + WINDOW + 50);
  const result = await outer.result();
  expect(result.content).toEqual(second.content);
  expect(seen.at(-1)).toMatchObject({ type: "done", message: { content: second.content } });
});

// F4: SDK frames that produce no Pi event (for example an input_json_delta stream) keep the clock alive.

/** Outstanding frame waits on the fake session, oldest first. */
const pendingFrames: (() => void)[] = [];

function frameSession() {
  const live = {
    ended: false,
    close: vi.fn(() => {
      live.ended = true;
    }),
    nextFrame: (_timeoutMs: number) =>
      new Promise<unknown>((resolve) =>
        pendingFrames.push(() =>
          resolve({ type: "stream_event", event: { type: "input_json_delta" } }),
        ),
      ),
  };
  return { managed: { session: live } as ManagedSessionLike };
}

test("frames that emit no Pi event reset the clock while they arrive, and the call stalls after the configured silence", async () => {
  vi.useFakeTimers();
  const { managed } = frameSession();
  const entries = new Map<string, ManagedSessionLike>([["s1", managed]]);
  const shared: SessionRegistryLike = {
    get: (key) => entries.get(key),
    set: (key, value) => void entries.set(key, value),
    drop: (key) => {
      entries.get(key)?.session.close();
      entries.delete(key);
    },
    closeAll: () => {},
  };
  const inner: FakeStream[] = [];
  let consume = (): Promise<unknown> => Promise.resolve();
  const modules = {
    stream: (_m: unknown, _c: unknown, options: unknown, deps: Record<string, unknown>) => {
      const s = new FakeStream();
      inner.push(s);
      const session = (deps.sessions as SessionRegistryLike).get("s1")!.session;
      const signal = (options as CallOptions).signal!;
      // The package consumes frames in a loop, pushing nothing to Pi for input_json_delta.
      consume = () => session.nextFrame!(1);
      signal.addEventListener("abort", () => {
        const end = message("aborted");
        s.push({ type: "error", reason: "aborted", error: end });
        s.end(end);
      });
      return s;
    },
    defaultDeps: {},
  } as unknown as DirectSdkModules;
  const outer = withInactivityTimeout({
    timeoutMs: LIMIT,
    interruptWindowMs: WINDOW,
    start: directSdkCalls(modules, shared),
    createStream: () => new FakeStream(),
  })(model, {}, { sessionId: "s1" });
  // Ten silent-to-Pi frames, each just inside the limit: no stall.
  for (let i = 0; i < 10; i++) {
    const pending = consume();
    await vi.advanceTimersByTimeAsync(LIMIT - 100);
    pendingFrames.shift()?.();
    await pending;
  }
  expect(inner[0].done).toBe(false);
  // Then silence for the configured limit: the call stalls and is interrupted.
  await vi.advanceTimersByTimeAsync(LIMIT);
  expect(inner[0].done).toBe(true);
  await vi.advanceTimersByTimeAsync(WINDOW + 200);
  expect((await outer.result()).errorMessage).toMatch(/^Claude stalled/);
});

test("a closed session that never ends fails the step without a respawn, and its exit poll stops", async () => {
  vi.useFakeTimers();
  // close() never ends this session: the SDK query never reports its end.
  const managed: ManagedSessionLike = { session: { ended: false, close: vi.fn() } };
  const entries = new Map<string, ManagedSessionLike>([["s1", managed]]);
  const shared: SessionRegistryLike = {
    get: (key) => entries.get(key),
    set: (key, value) => void entries.set(key, value),
    drop: (key) => {
      entries.get(key)?.session.close();
      entries.delete(key);
    },
    closeAll: () => {},
  };
  let starts = 0;
  const modules = {
    stream: (_m: unknown, _c: unknown, options: unknown, deps: Record<string, unknown>) => {
      starts++;
      const s = new FakeStream();
      const sessions = deps.sessions as SessionRegistryLike;
      sessions.get("s1");
      // The interrupt is not acknowledged: the package drops the session and ends the call.
      (options as CallOptions).signal!.addEventListener("abort", () => {
        sessions.drop("s1");
        const end = message("aborted");
        s.push({ type: "error", reason: "aborted", error: end });
        s.end(end);
      });
      return s;
    },
    defaultDeps: {},
  } as unknown as DirectSdkModules;
  const outer = withInactivityTimeout({
    timeoutMs: LIMIT,
    interruptWindowMs: WINDOW,
    exitWaitMs: 2_000,
    start: directSdkCalls(modules, shared),
    createStream: () => new FakeStream(),
  })(model, {}, { sessionId: "s1" });
  await vi.advanceTimersByTimeAsync(LIMIT + WINDOW + 2_000);
  const result = await outer.result();
  expect(result.errorMessage).toContain("did not exit");
  expect(starts).toBe(1);
  expect(vi.getTimerCount()).toBe(0);
});

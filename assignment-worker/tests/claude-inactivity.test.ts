import { promises as fs } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS,
  INACTIVITY_SETTING,
  INTERRUPT_WINDOW_MS,
  UPSTREAM_INTERRUPT_GRACE_MS,
  backstopTimeoutMs,
  claudeInactivityTimeoutMs,
  withInactivityTimeout,
  type CallOptions,
  type EventStreamLike,
  type InnerCall,
  type Message,
  type StreamEvent,
} from "../claude-inactivity.ts";
import { FakeStream } from "./fake-stream.ts";

const TIMEOUT = DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS;
const model = { id: "claude-haiku-5-5", api: "claude-directsdk", provider: "claude-directsdk" };

const message = (stopReason: string, extra: Partial<Message> = {}): Message => ({
  role: "assistant",
  content: [],
  ...model,
  model: model.id,
  stopReason,
  ...extra,
});

/**
 * How the fake package answers the wrapper's abort, as pi-claude-directsdk@1.0.2 does:
 * ack  - Claude acknowledges the interrupt; the call ends as aborted and the session is kept.
 * nack - the interrupt is not acknowledged within the package's 3 s grace; it closes the session.
 * hang - the call never settles until its process is closed.
 */
type Mode = "ack" | "nack" | "hang";

interface FakeCall {
  context: unknown;
  options: CallOptions;
  stream: FakeStream;
  terminate: ReturnType<typeof vi.fn>;
  emit(event: StreamEvent): void;
  finish(stopReason?: string, extra?: Partial<Message>): void;
}

function harness(modes: Mode[] = [], timeoutMs = TIMEOUT) {
  const calls: FakeCall[] = [];
  const log = vi.fn();
  const start = vi.fn(
    (_model: typeof model, context: unknown, options: CallOptions, onActivity: () => void) => {
      const stream = new FakeStream();
      const mode = modes[calls.length] ?? "ack";
      let kept = false;
      const endAborted = () => {
        const end = message("aborted", { errorMessage: "Claude request cancelled" });
        stream.push({ type: "error", reason: "aborted", error: end });
        stream.end(end);
      };
      // Closing the process ends a waiting call (the package's frames channel closes).
      const terminate = vi.fn(() => {
        kept = false;
        if (!stream.done) endAborted();
      });
      options.signal!.addEventListener("abort", () => {
        if (mode === "ack")
          setTimeout(() => {
            kept = true;
            endAborted();
          }, 100);
        if (mode === "nack") setTimeout(endAborted, UPSTREAM_INTERRUPT_GRACE_MS);
      });
      const emit = (event: StreamEvent) => {
        // The production adapter reports activity synchronously from the package's push.
        onActivity();
        stream.push(event);
      };
      calls.push({
        context,
        options,
        stream,
        terminate,
        emit,
        finish: (stopReason = "stop", extra = {}) => {
          const final = message(stopReason, extra);
          emit({ type: "done", reason: stopReason, message: final });
          stream.end(final);
        },
      });
      return {
        stream,
        terminate,
        interruptOutcome: () => Promise.resolve(kept),
      } satisfies InnerCall;
    },
  );
  const stream = withInactivityTimeout({
    timeoutMs,
    start,
    createStream: () => new FakeStream(),
    log,
  });
  return { calls, start, stream, log };
}

/** Collects the events the wrapper passes to Pi. */
function drain(outer: EventStreamLike): StreamEvent[] {
  const seen: StreamEvent[] = [];
  void (async () => {
    for await (const event of outer) seen.push(event);
  })();
  return seen;
}

const text = (delta: string): StreamEvent => ({
  type: "text_delta",
  partial: message("pending", { content: [{ type: "text", text: delta }] }),
});

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

// A1: configuration.

test("the inactivity limit defaults to 8 minutes and accepts a positive whole number of milliseconds", () => {
  expect(DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS).toBe(480_000);
  expect(INACTIVITY_SETTING).toBe("battutaClaudeInactivity.timeoutMs");
  expect(claudeInactivityTimeoutMs(600_000)).toBe(600_000);
});

test("the default limit equals the [worker] value in bots/worker/bot.toml", async () => {
  const manifest = await fs.readFile(
    join(import.meta.dirname, "../../bots/worker/bot.toml"),
    "utf8",
  );
  const match = /^claude_inactivity_timeout_ms = (\d+)$/m.exec(manifest);
  expect(match).not.toBeNull();
  expect(Number(match![1])).toBe(DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS);
  expect(DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS).toBe(480_000);
});

test.each([
  0,
  -1,
  1.5,
  Number.NaN,
  Number.MAX_SAFE_INTEGER + 1,
  "600000",
  true,
  null,
  undefined,
  {},
])("an invalid inactivity limit %j is refused", (value) => {
  expect(() => claudeInactivityTimeoutMs(value)).toThrow(
    "battutaClaudeInactivity.timeoutMs must be a positive whole number of milliseconds",
  );
});

test("the wrapper clock stalls at the configured limit, overriding the caller's, and the package gets a later backstop", async () => {
  const { calls, stream } = harness();
  const outer = stream(model, { messages: [] }, { sessionId: "s1", timeoutMs: 1_800_000 });
  const signal = calls[0].options.signal!;
  await vi.advanceTimersByTimeAsync(480_000 - 1);
  expect(signal.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  // The wrapper clock governs at exactly 480000 ms.
  expect(signal.aborted).toBe(true);
  // The package's own deadline is a backstop strictly after the clock plus the interrupt window.
  expect(calls[0].options.timeoutMs).toBe(backstopTimeoutMs(480_000));
  expect(calls[0].options.timeoutMs).toBeGreaterThan(480_000 + INTERRUPT_WINDOW_MS);
  expect(calls[0].options.sessionId).toBe("s1");
  await vi.advanceTimersByTimeAsync(INTERRUPT_WINDOW_MS);
  expect((await outer.result()).errorMessage).toMatch(/^Claude stalled: .*session kept$/);
});

test("the limit is not a delegate template timeout nor the permission-wait limit", async () => {
  const root = join(import.meta.dirname, "..", "..");
  const templates = join(root, "bots", "worker", ".pi", "delegate", "templates", "claude");
  const wallClocks: number[] = [];
  for (const name of await fs.readdir(templates)) {
    const match = /^timeout:\s*(\d+)\s*$/m.exec(await fs.readFile(join(templates, name), "utf8"));
    if (match) wallClocks.push(Number(match[1]) * 1000);
  }
  // The templates keep their own wall-clock values (seconds), untouched by this setting.
  expect(wallClocks.sort()).toEqual([1_200_000, 1_200_000, 1_200_000, 1_800_000]);
  const proxy = await fs.readFile(join(root, "assignment-worker", "claude-proxy.ts"), "utf8");
  const unanswered = Number(/UNANSWERED_LIMIT_MS = ([\d_]+);/.exec(proxy)![1].replaceAll("_", ""));
  expect(unanswered).toBe(600_000);
  const { calls, stream } = harness();
  const outer = stream(model, { messages: [] });
  calls[0].finish();
  await outer.result();
  expect(calls[0].options.timeoutMs).toBe(backstopTimeoutMs(DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS));
  expect([...wallClocks, unanswered]).not.toContain(DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS);
});

// A2: inactivity, not total duration; Pi tool execution is not counted.

test("a long turn that keeps emitting events runs past 8 minutes, and stalls only after the last event", async () => {
  const { calls, start, stream } = harness(["ack"]);
  const outer = stream(model, { messages: [] });
  const seen = drain(outer);
  calls[0].emit({ type: "start", partial: message("pending") });
  for (let minute = 1; minute <= 20; minute++) {
    await vi.advanceTimersByTimeAsync(60_000);
    calls[0].emit(text(`minute ${minute}`));
  }
  // Just under the limit after the last event.
  await vi.advanceTimersByTimeAsync(TIMEOUT - 1);
  expect(calls[0].options.signal!.aborted).toBe(false);
  // 28 minutes in, the turn is still live; silence for the full limit after the last event is a stall.
  await vi.advanceTimersByTimeAsync(1);
  expect(calls[0].options.signal!.aborted).toBe(true);
  await vi.advanceTimersByTimeAsync(INTERRUPT_WINDOW_MS);
  const result = await outer.result();
  expect(result.errorMessage).toMatch(/^Claude stalled: .*session kept$/);
  expect(start).toHaveBeenCalledTimes(1);
  expect(seen.filter((event) => event.type === "text_delta")).toHaveLength(20);
  expect(vi.getTimerCount()).toBe(0);
});

test("the clock expires exactly at the limit after the last event", async () => {
  const { calls, stream } = harness(["ack"]);
  const outer = stream(model, { messages: [] });
  calls[0].emit({ type: "start", partial: message("pending") });
  await vi.advanceTimersByTimeAsync(TIMEOUT - 1);
  expect(calls[0].options.signal!.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  expect(calls[0].options.signal!.aborted).toBe(true);
  await vi.advanceTimersByTimeAsync(INTERRUPT_WINDOW_MS);
  await outer.result();
});

test("the time Pi spends executing a tool between calls is not counted", async () => {
  const { calls, start, stream } = harness();
  const context = { messages: [{ role: "user", content: "go" }] };
  const first = stream(model, context, { sessionId: "s1" });
  calls[0].emit({ type: "start", partial: message("pending") });
  calls[0].emit({ type: "toolcall_end" });
  calls[0].finish("toolUse");
  expect((await first.result()).stopReason).toBe("toolUse");
  // The call ended at the tool boundary: no clock runs while Pi executes the tool.
  expect(vi.getTimerCount()).toBe(0);
  await vi.advanceTimersByTimeAsync(30 * 60_000);
  const second = stream(
    model,
    { messages: [...context.messages, { role: "toolResult", toolCallId: "t1" }] },
    { sessionId: "s1" },
  );
  expect(vi.getTimerCount()).toBe(1);
  calls[1].emit({ type: "start", partial: message("pending") });
  await vi.advanceTimersByTimeAsync(60_000);
  calls[1].finish();
  expect((await second.result()).stopReason).toBe("stop");
  expect(start).toHaveBeenCalledTimes(2);
  expect(calls.every((call) => !call.options.signal!.aborted)).toBe(true);
  expect(vi.getTimerCount()).toBe(0);
});

// A3: graceful interrupt first.

test("an acknowledged interrupt fails the step with a clean timeout and never closes the process", async () => {
  const { calls, start, stream } = harness(["ack"]);
  const outer = stream(model, { messages: [] }, { sessionId: "s1" });
  calls[0].emit({ type: "start", partial: message("pending") });
  await vi.advanceTimersByTimeAsync(TIMEOUT);
  // The wrapper's own abort is the package's graceful interrupt trigger.
  expect(calls[0].options.signal!.aborted).toBe(true);
  await vi.advanceTimersByTimeAsync(100);
  const result = await outer.result();
  expect(result.stopReason).toBe("error");
  expect(result.errorMessage).toBe(
    "Claude stalled: no progress for 480s (inactivity limit); the turn was interrupted and the Claude session kept",
  );
  expect(calls[0].terminate).not.toHaveBeenCalled();
  expect(start).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

// A4: bounded recovery.

test("an unacknowledged interrupt closes the process and retries once in a fresh one", async () => {
  const { calls, start, stream, log } = harness(["nack"]);
  const context = { messages: [{ role: "user", content: "go" }] };
  const outer = stream(model, context, { sessionId: "s1" });
  const seen = drain(outer);
  calls[0].emit({ type: "start", partial: message("pending") });
  calls[0].emit(text("partial"));
  await vi.advanceTimersByTimeAsync(TIMEOUT + 3_000);
  expect(calls[0].terminate).toHaveBeenCalledTimes(1);
  expect(start).toHaveBeenCalledTimes(2);
  expect(calls[1].context).toBe(context);
  expect(calls[1].options.sessionId).toBe("s1");
  calls[1].emit({ type: "start", partial: message("pending") });
  calls[1].emit(text("recovered"));
  calls[1].finish();
  const result = await outer.result();
  expect(result.stopReason).toBe("stop");
  // Pi sees one step: the recovery attempt's start is not repeated.
  expect(seen.filter((event) => event.type === "start")).toHaveLength(1);
  expect(log).toHaveBeenCalledWith(
    "Claude stalled: no progress for 480s (inactivity limit), Claude did not acknowledge the interrupt; closed its process and retrying once in a fresh one",
  );
  expect(vi.getTimerCount()).toBe(0);
});

test("an interrupt that never settles is cut off after the bounded window and the process is closed", async () => {
  const { calls, start, stream } = harness(["hang", "ack"]);
  const outer = stream(model, { messages: [] });
  await vi.advanceTimersByTimeAsync(TIMEOUT);
  expect(calls[0].options.signal!.aborted).toBe(true);
  await vi.advanceTimersByTimeAsync(INTERRUPT_WINDOW_MS - 1);
  expect(calls[0].terminate).not.toHaveBeenCalled();
  expect(start).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  expect(calls[0].terminate).toHaveBeenCalledTimes(1);
  expect(start).toHaveBeenCalledTimes(2);
  calls[1].finish();
  expect((await outer.result()).stopReason).toBe("stop");
  expect(INTERRUPT_WINDOW_MS).toBe(3_500);
  expect(vi.getTimerCount()).toBe(0);
});

test("a second stall ends the step with a clean failure naming it, and no third attempt", async () => {
  const { calls, start, stream } = harness(["hang", "hang"]);
  const outer = stream(model, { messages: [] });
  await vi.advanceTimersByTimeAsync(TIMEOUT + INTERRUPT_WINDOW_MS);
  expect(start).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(TIMEOUT + INTERRUPT_WINDOW_MS);
  const result = await outer.result();
  expect(result.stopReason).toBe("error");
  expect(result.errorMessage).toBe(
    "Claude stalled twice (second stall): no progress for 480s (inactivity limit) again on the single recovery attempt in a fresh process (the interrupt did not settle within 3.5s; its process was closed); giving up after 2 attempts",
  );
  expect(calls[1].terminate).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(60 * 60_000);
  expect(start).toHaveBeenCalledTimes(2);
  expect(vi.getTimerCount()).toBe(0);
});

test("a second stall whose interrupt is acknowledged also ends the step", async () => {
  const { start, stream } = harness(["nack", "ack"]);
  const outer = stream(model, { messages: [] });
  await vi.advanceTimersByTimeAsync(TIMEOUT + 3_000 + TIMEOUT + 100);
  const result = await outer.result();
  expect(result.errorMessage).toContain("second stall");
  expect(result.errorMessage).toContain("the interrupt was acknowledged");
  expect(start).toHaveBeenCalledTimes(2);
  expect(vi.getTimerCount()).toBe(0);
});

test("a recovery attempt that fails surfaces a clean failure naming the stall", async () => {
  const { calls, start, stream } = harness(["nack"]);
  const outer = stream(model, { messages: [] });
  await vi.advanceTimersByTimeAsync(TIMEOUT + 3_000);
  const failed = message("error", { errorMessage: "Claude Code transport: exited" });
  calls[1].emit({ type: "error", reason: "error", error: failed });
  calls[1].stream.end(failed);
  const result = await outer.result();
  expect(result.stopReason).toBe("error");
  expect(result.errorMessage).toBe(
    "Claude request failed: Claude stalled (Claude did not acknowledge the interrupt) and the single recovery attempt in a fresh process failed: Claude Code transport: exited",
  );
  expect(start).toHaveBeenCalledTimes(2);
  expect(vi.getTimerCount()).toBe(0);
});

test("a failure that is not a stall is passed through untouched and never retried", async () => {
  const { calls, start, stream } = harness();
  const outer = stream(model, { messages: [] });
  const failed = message("error", { errorMessage: "Native request failed: overloaded" });
  calls[0].emit({ type: "error", reason: "error", error: failed });
  calls[0].stream.end(failed);
  expect(await outer.result()).toEqual(failed);
  await vi.advanceTimersByTimeAsync(60 * 60_000);
  expect(start).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

// A5: cancellation and safety.

test("an external abort reaches the call at once, skips grace and recovery, and reports aborted", async () => {
  const { calls, start, stream } = harness(["hang"]);
  const external = new AbortController();
  const outer = stream(model, { messages: [] }, { signal: external.signal });
  calls[0].emit({ type: "start", partial: message("pending") });
  await vi.advanceTimersByTimeAsync(60_000);
  external.abort();
  expect(calls[0].options.signal!.aborted).toBe(true);
  const result = await outer.result();
  expect(result.stopReason).toBe("aborted");
  expect(vi.getTimerCount()).toBe(0);
  await vi.advanceTimersByTimeAsync(60 * 60_000);
  expect(start).toHaveBeenCalledTimes(1);
  expect(calls[0].terminate).not.toHaveBeenCalled();
});

test("an external abort during the interrupt window ends the step without recovery", async () => {
  const { calls, start, stream } = harness(["hang"]);
  const external = new AbortController();
  const outer = stream(model, { messages: [] }, { signal: external.signal });
  await vi.advanceTimersByTimeAsync(TIMEOUT + 1_000);
  // The stall interrupt has fired and the window is still open: nothing is closed and no respawn has started.
  expect(calls[0].options.signal!.aborted).toBe(true);
  expect(calls[0].terminate).not.toHaveBeenCalled();
  expect(start).toHaveBeenCalledTimes(1);
  external.abort();
  expect((await outer.result()).stopReason).toBe("aborted");
  expect(vi.getTimerCount()).toBe(0);
  await vi.advanceTimersByTimeAsync(60 * 60_000);
  expect(start).toHaveBeenCalledTimes(1);
  expect(calls[0].terminate).not.toHaveBeenCalled();
});

test("an already cancelled call is passed to the package cancelled and reported aborted", async () => {
  const { calls, start, stream } = harness();
  const external = new AbortController();
  external.abort();
  const outer = stream(model, { messages: [] }, { signal: external.signal });
  expect(start).toHaveBeenCalledTimes(1);
  expect(calls[0].options.signal!.aborted).toBe(true);
  expect((await outer.result()).stopReason).toBe("aborted");
  expect(vi.getTimerCount()).toBe(0);
});

test("recovery never re-runs a Pi tool that already returned a result", async () => {
  // Pi executed this tool once, before the call; its result is part of the transcript.
  const executed = vi.fn();
  executed("t1");
  const context = {
    messages: [
      { role: "user", content: "go" },
      {
        role: "assistant",
        stopReason: "toolUse",
        content: [{ type: "toolCall", id: "t1", name: "bash" }],
      },
      { role: "toolResult", toolCallId: "t1", content: [{ type: "text", text: "ok" }] },
    ],
  };
  const snapshot = structuredClone(context);
  const { calls, start, stream } = harness(["nack"]);
  const outer = stream(model, context, { sessionId: "s1" });
  await vi.advanceTimersByTimeAsync(TIMEOUT + 3_000);
  expect(start).toHaveBeenCalledTimes(2);
  // The fresh attempt continues from the recorded tool result; it is not asked to call the tool again.
  expect(calls[1].context).toBe(context);
  expect(context).toEqual(snapshot);
  const withoutSignal = (options: CallOptions) =>
    Object.fromEntries(Object.entries(options).filter(([key]) => key !== "signal"));
  const firstOptions = withoutSignal(calls[0].options);
  const secondOptions = withoutSignal(calls[1].options);
  // Same options: recovery changes no tool set and no permission mode.
  expect(secondOptions).toEqual(firstOptions);
  calls[1].finish();
  expect((await outer.result()).stopReason).toBe("stop");
  expect(executed).toHaveBeenCalledTimes(1);
});

test("a tool call issued before a stall is executed once by Pi, counted across both attempts", async () => {
  // A fake Pi tool and the part of Pi's agent loop that runs it: tool calls of a toolUse result with no result yet.
  let executions = 0;
  const context: { messages: Record<string, unknown>[] } = {
    messages: [{ role: "user", content: "go" }],
  };
  const runTools = (result: Message): void => {
    context.messages.push(result);
    if (result.stopReason !== "toolUse") return;
    for (const block of result.content as { type: string; id?: string }[]) {
      if (block.type !== "toolCall") continue;
      if (context.messages.some((m) => m.role === "toolResult" && m.toolCallId === block.id))
        continue;
      executions++;
      context.messages.push({ role: "toolResult", toolCallId: block.id, content: [] });
    }
  };
  const toolUse = (id: string) =>
    message("toolUse", { content: [{ type: "toolCall", id, name: "bash", arguments: {} }] });
  // Like Claude in a fresh process, an attempt asks for the tool again unless the transcript holds its result.
  const ask = (call: FakeCall, id: string) => {
    call.emit({ type: "start", partial: message("pending") });
    call.emit({ type: "toolcall_end", partial: toolUse(id) });
  };
  const { calls, start, stream } = harness(["ack", "nack", "nack"]);
  // Step 1 issues t1; Pi runs it once.
  const first = stream(model, context, { sessionId: "s1" });
  ask(calls[0], "t1");
  calls[0].finish("toolUse", toolUse("t1"));
  runTools(await first.result());
  expect(executions).toBe(1);
  // Step 2 issues t2, then stalls with an unacknowledged interrupt.
  const second = stream(model, context, { sessionId: "s1" });
  ask(calls[1], "t2");
  await vi.advanceTimersByTimeAsync(TIMEOUT + INTERRUPT_WINDOW_MS);
  // A fresh process would issue t2 again and Pi would run it; the wrapper must not start one.
  if (calls[2]) {
    ask(calls[2], "t2");
    calls[2].finish("toolUse", toolUse("t2"));
  }
  runTools(await second.result());
  expect(start).toHaveBeenCalledTimes(2);
  expect(executions).toBe(1);
});

test("a stall after Claude issued a tool call closes the process and is not retried", async () => {
  const { calls, start, stream } = harness(["nack"]);
  const outer = stream(model, { messages: [] });
  calls[0].emit({ type: "start", partial: message("pending") });
  calls[0].emit({ type: "toolcall_end" });
  await vi.advanceTimersByTimeAsync(TIMEOUT + 3_000);
  const result = await outer.result();
  expect(result.errorMessage).toContain(
    "not retried because Claude had already issued a tool call",
  );
  expect(calls[0].terminate).toHaveBeenCalledTimes(1);
  expect(start).toHaveBeenCalledTimes(1);
  expect(vi.getTimerCount()).toBe(0);
});

test("the wrapper's own stall failures avoid the wording Pi retries automatically", async () => {
  // pi-ai 1.6.1 isRetryableAssistantError treats "timeout" / "timed out" as transient and would repeat the step.
  const retryable = /time[ds]?.?out/i;
  const messages: string[] = [];
  for (const modes of [["ack"], ["hang", "hang"]] as Mode[][]) {
    const { stream } = harness(modes);
    const outer = stream(model, { messages: [] });
    await vi.advanceTimersByTimeAsync(2 * (TIMEOUT + INTERRUPT_WINDOW_MS));
    messages.push((await outer.result()).errorMessage!);
  }
  const { calls, stream } = harness(["nack"]);
  const outer = stream(model, { messages: [] });
  calls[0].emit({ type: "toolcall_end" });
  await vi.advanceTimersByTimeAsync(TIMEOUT + 3_000);
  messages.push((await outer.result()).errorMessage!);
  expect(messages).toHaveLength(3);
  for (const text of messages) {
    expect(text).toMatch(/^Claude stalled/);
    expect(text).not.toMatch(retryable);
  }
});

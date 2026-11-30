/**
 * The worker's inactivity clock for the direct Claude SDK provider (pi-claude-directsdk).
 *
 * A model call that emits nothing for `timeoutMs` is a stall. The wrapper first interrupts Claude gracefully. If the
 * interrupt is acknowledged, the step fails with a timeout error and the Claude session is kept. If the interrupt
 * is not acknowledged, or the call does not settle in time, the call's Claude process is closed and the same step
 * is tried once more in a fresh process. A second stall or failure ends the step; there is no third attempt.
 *
 * The clock runs only inside one model call. A call ends when Claude asks Pi to run a tool, so the time Pi spends
 * executing tools is never counted; the next call, carrying the tool results, starts a new clock.
 */

/** The worker setting, in the bot's `WORKER` environment prefix (bots/worker/bot.toml). */
export const INACTIVITY_ENV = "WORKER_CLAUDE_INACTIVITY_TIMEOUT_MS";
/** Eight minutes. */
export const DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS = 480_000;
/** pi-claude-directsdk@1.0.2 `INTERRUPT_GRACE_MS` (src/sdk/session.ts); the package hard-codes it. */
export const UPSTREAM_INTERRUPT_GRACE_MS = 3_000;
/** Time beyond the package's grace for the interrupted call to report back. */
export const INTERRUPT_MARGIN_MS = 500;
/** How long a stalled call may take to settle after the interrupt before its process is closed. */
export const INTERRUPT_WINDOW_MS = UPSTREAM_INTERRUPT_GRACE_MS + INTERRUPT_MARGIN_MS;

/** The configured inactivity limit in milliseconds: a positive integer, or the default when unset. */
export function claudeInactivityTimeoutMs(env: Record<string, string | undefined>): number {
  const raw = env[INACTIVITY_ENV]?.trim();
  if (!raw) return DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS;
  const value = Number(raw);
  if (!/^[1-9][0-9]*$/.test(raw) || !Number.isSafeInteger(value))
    throw new Error(`${INACTIVITY_ENV} must be a positive whole number of milliseconds`);
  return value;
}

/** The parts of a pi-ai assistant message this wrapper reads or writes. */
export interface Message {
  stopReason?: string;
  errorMessage?: string;
  [key: string]: unknown;
}

/** A pi-ai `AssistantMessageEvent`, reduced to the fields the wrapper routes on. */
export interface StreamEvent {
  type: string;
  reason?: string;
  partial?: Message;
  message?: Message;
  error?: Message;
}

/** The surface of pi-ai's `AssistantMessageEventStream` that Pi and the wrapper use. */
export interface EventStreamLike extends AsyncIterable<StreamEvent> {
  push(event: StreamEvent): void;
  end(result?: Message): void;
  result(): Promise<Message>;
}

export interface ModelLike {
  id: string;
  api: string;
  provider: string;
}

export interface CallOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  sessionId?: string;
}

/** One direct-SDK model call, as the wrapper controls it. */
export interface InnerCall {
  stream: EventStreamLike;
  /**
   * After an interrupted call has settled: true when Claude acknowledged the interrupt and the session is still
   * live, false when the package closed it.
   */
  interruptOutcome: () => Promise<boolean>;
  /** Close this call's Claude process and detach the call from the shared sessions. Idempotent. */
  terminate: () => void;
}

export interface InactivityConfig<M extends ModelLike, C, O extends CallOptions> {
  timeoutMs: number;
  /** Defaults to INTERRUPT_WINDOW_MS. */
  interruptWindowMs?: number;
  /** Starts one call. `onActivity` must be called synchronously whenever the call emits an event. */
  start: (model: M, context: C, options: O, onActivity: () => void) => InnerCall;
  createStream: () => EventStreamLike;
  log?: (message: string) => void;
}

type Outcome =
  | { kind: "finished"; event: StreamEvent; result: Message }
  | { kind: "aborted" }
  /** Claude acknowledged the interrupt; the session was kept. */
  | { kind: "interrupted" }
  /** The interrupt failed or stalled; the call's process was closed. */
  | { kind: "terminated"; detail: string };

const ZERO_USAGE = {
  input: 0,
  output: 0,
  cacheRead: 0,
  cacheWrite: 0,
  totalTokens: 0,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
};

const seconds = (ms: number) => `${Math.round(ms / 100) / 10}s`;

/** Wrap a direct-SDK `streamSimple` with the inactivity clock and bounded recovery. */
export function withInactivityTimeout<M extends ModelLike, C, O extends CallOptions>(
  config: InactivityConfig<M, C, O>,
): (model: M, context: C, options?: O) => EventStreamLike {
  const { timeoutMs, start, createStream } = config;
  const windowMs = config.interruptWindowMs ?? INTERRUPT_WINDOW_MS;
  const log = config.log ?? (() => {});
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs <= 0)
    throw new Error("timeoutMs must be a positive whole number of milliseconds");

  return (model, context, options) => {
    const outer = createStream();
    const external = options?.signal;
    let started = false;
    let partial: Message | undefined;
    // A completed tool call is never retried, even though Pi has not run it yet (design.md, invariants).
    let toolCallIssued = false;

    const failure = (reason: "error" | "aborted", text: string): void => {
      const message: Message = {
        role: "assistant",
        content: [],
        api: model.api,
        provider: model.provider,
        model: model.id,
        usage: ZERO_USAGE,
        timestamp: Date.now(),
        ...partial,
        stopReason: reason,
        errorMessage: text,
      };
      outer.push({ type: "error", reason, error: message });
      outer.end(message);
    };

    const attempt = (number: 1 | 2): Promise<Outcome> =>
      new Promise<Outcome>((resolve) => {
        const controller = new AbortController();
        let state = "streaming" as "streaming" | "interrupting" | "over";
        let clock: ReturnType<typeof setTimeout> | undefined;
        let window: ReturnType<typeof setTimeout> | undefined;
        let call: InnerCall | undefined;

        const settle = (outcome: Outcome): void => {
          if (state === "over") return;
          state = "over";
          clearTimeout(clock);
          clearTimeout(window);
          clock = window = undefined;
          external?.removeEventListener("abort", onExternalAbort);
          resolve(outcome);
        };
        const terminate = (detail: string): void => {
          call?.terminate();
          settle({ kind: "terminated", detail });
        };
        const arm = (): void => {
          if (state !== "streaming") return;
          clearTimeout(clock);
          clock = setTimeout(onStall, timeoutMs);
        };
        function onExternalAbort(): void {
          // Cancellation wins over every timer: no grace, no recovery.
          controller.abort();
          settle({ kind: "aborted" });
        }
        function onStall(): void {
          clock = undefined;
          state = "interrupting";
          log(
            `Claude made no progress for ${seconds(timeoutMs)} (attempt ${number}); interrupting the turn`,
          );
          // The package answers its abort signal with a graceful interrupt of the Claude session.
          window = setTimeout(
            () => terminate(`the interrupt did not settle within ${seconds(windowMs)}`),
            windowMs,
          );
          controller.abort();
        }
        const interruptSettled = (): void => {
          if (!call) return;
          const settled = call;
          settled.interruptOutcome().then(
            (kept) => {
              if (state !== "interrupting") return;
              if (kept) settle({ kind: "interrupted" });
              else terminate("Claude did not acknowledge the interrupt");
            },
            () => {
              if (state === "interrupting") terminate("the interrupt outcome was unavailable");
            },
          );
        };

        // Already cancelled: the package still sees the cancelled call, so it can stop a turn parked on tools.
        const cancelled = external?.aborted === true;
        if (cancelled) controller.abort();
        else external?.addEventListener("abort", onExternalAbort, { once: true });
        arm();
        try {
          call = start(
            model,
            context,
            { ...options, timeoutMs, signal: controller.signal } as O,
            arm,
          );
          if (cancelled) return settle({ kind: "aborted" });
        } catch (error) {
          if (cancelled) return settle({ kind: "aborted" });
          settle({
            kind: "finished",
            event: { type: "error", reason: "error" },
            result: {
              stopReason: "error",
              errorMessage: error instanceof Error ? error.message : String(error),
            },
          });
          return;
        }
        const stream = call.stream;
        void (async () => {
          try {
            for await (const event of stream) {
              if (state === "over") return;
              const terminal = event.type === "done" || event.type === "error";
              if (state === "interrupting") {
                // An interrupted step's output is discarded; only its end matters.
                if (terminal) break;
                continue;
              }
              arm();
              if (terminal) {
                settle({ kind: "finished", event, result: await stream.result() });
                return;
              }
              if (event.type === "toolcall_end") toolCallIssued = true;
              if (event.partial) partial = event.partial;
              // The recovery attempt continues the step Pi already started.
              if (event.type === "start" && started) continue;
              if (event.type === "start") started = true;
              outer.push(event);
            }
            if (state === "interrupting") interruptSettled();
            else if (state === "streaming") {
              const result = await stream.result();
              settle({
                kind: "finished",
                event:
                  result.stopReason === "error" || result.stopReason === "aborted"
                    ? { type: "error", reason: result.stopReason, error: result }
                    : { type: "done", reason: result.stopReason, message: result },
                result,
              });
            }
          } catch (error) {
            if (state === "interrupting") interruptSettled();
            else
              settle({
                kind: "finished",
                event: { type: "error", reason: "error" },
                result: {
                  stopReason: "error",
                  errorMessage: error instanceof Error ? error.message : String(error),
                },
              });
          }
        })();
      });

    const forward = (outcome: Extract<Outcome, { kind: "finished" }>, prefix?: string): void => {
      const { event, result } = outcome;
      if (event.type === "done") {
        outer.push(event);
        outer.end(result);
        return;
      }
      const reason = event.reason === "aborted" ? "aborted" : "error";
      const text = result.errorMessage ?? "Claude request failed";
      if (!prefix && event.error) {
        outer.push(event);
        outer.end(result);
        return;
      }
      failure(reason, prefix ? `${prefix}: ${text}` : text);
    };

    void (async () => {
      const first = await attempt(1);
      if (first.kind === "finished") return forward(first);
      if (first.kind === "aborted") return failure("aborted", "Claude request cancelled");
      // Worded so Pi's automatic retry (pi-ai isRetryableAssistantError matches "timeout" and "timed out") does not
      // repeat a step this wrapper has already ended: recovery is bounded here, not by Pi.
      const stalled = `Claude stalled: no progress for ${seconds(timeoutMs)} (inactivity limit)`;
      if (first.kind === "interrupted")
        return failure("error", `${stalled}; the turn was interrupted and the Claude session kept`);
      if (toolCallIssued)
        return failure(
          "error",
          `${stalled}, ${first.detail}; the Claude process was closed and the step is not retried because Claude had already issued a tool call`,
        );
      if (external?.aborted) return failure("aborted", "Claude request cancelled");
      log(`${stalled}, ${first.detail}; closed its process and retrying once in a fresh one`);
      const second = await attempt(2);
      if (second.kind === "aborted") return failure("aborted", "Claude request cancelled");
      if (second.kind === "finished") {
        if (second.event.type === "done") return forward(second);
        if (second.event.reason === "aborted") return forward(second);
        return forward(
          second,
          `Claude request failed: Claude stalled (${first.detail}) and the single recovery attempt in a fresh process failed`,
        );
      }
      const detail =
        second.kind === "interrupted"
          ? "the interrupt was acknowledged"
          : `${second.detail}; its process was closed`;
      failure(
        "error",
        `Claude stalled twice (second stall): no progress for ${seconds(timeoutMs)} (inactivity limit) again on the single recovery attempt in a fresh process (${detail}); giving up after 2 attempts`,
      );
    })();
    return outer;
  };
}

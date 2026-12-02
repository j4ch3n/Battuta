import { afterEach, describe, expect, test, vi } from "vitest";
import { connectChannel, type WorkerMessage } from "../delegate-channel.ts";
import { createDelegateRuns, interruptedNotice, type ToolResult } from "../delegate-runs.ts";
import { groupAlive, signalGroup, waitGroupGone } from "../process-group.ts";

vi.mock("../process-group.ts", () => ({
  signalGroup: vi.fn(() => true),
  groupAlive: vi.fn(() => false),
  waitGroupGone: vi.fn(() => Promise.resolve(true)),
}));

const cleanups: (() => unknown)[] = [];
afterEach(async () => {
  for (const cleanup of cleanups.splice(0).reverse()) await cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

/** One package call as the worker made it: the run env it saw, and handles to finish it. */
type Attempt = {
  env: { socket: string; token: string; dirs: string[]; effort?: string };
  signal: AbortSignal;
  onUpdate: (partial: unknown) => void;
  resolve(text?: string): void;
  reject(error: Error): void;
};

function fakeExecute() {
  const attempts: Attempt[] = [];
  const execute = (signal: AbortSignal, onUpdate: (partial: unknown) => void) =>
    new Promise<ToolResult>((resolve, reject) => {
      attempts.push({
        env: {
          socket: process.env.BATTUTA_DELEGATE_SOCKET!,
          token: process.env.BATTUTA_DELEGATE_TOKEN!,
          dirs: JSON.parse(process.env.BATTUTA_DELEGATE_DIRS ?? "[]") as string[],
          effort: process.env.BATTUTA_DELEGATE_EFFORT,
        },
        signal,
        onUpdate,
        resolve: (text = "done") => resolve({ content: [{ type: "text", text }] }),
        reject,
      });
      signal.addEventListener("abort", () => reject(new Error("cancelled")));
    });
  return { execute, attempts };
}

async function setup(options: { maxRuns?: number } = {}) {
  const pi = { sendMessage: vi.fn(), appendEntry: vi.fn() };
  const runs = await createDelegateRuns(pi as never, {
    maxRuns: options.maxRuns ?? 3,
    inactivityMs: 300_000,
  });
  cleanups.push(() => runs.close());
  return { pi, runs };
}

/** Plays the launcher (reports the group) and the Claude proxy (announces the session) of an attempt. */
async function launch(
  attempt: Attempt,
  { pgid = 4242, sessionId = "s-1", proxy: connected = true } = {},
) {
  const launcher = await connectChannel(attempt.env.socket, attempt.env.token, "launcher");
  launcher.send({ type: "launched", pgid });
  launcher.close();
  if (!connected) return { proxy: undefined, received: [] as WorkerMessage[] };
  const proxy = await connectChannel(attempt.env.socket, attempt.env.token);
  const received: WorkerMessage[] = [];
  proxy.onMessage((message) => received.push(message));
  if (sessionId) proxy.send({ type: "started", sessionId });
  cleanups.push(() => proxy.close());
  return { proxy, received };
}

const input = (cwd = "/work/a") => ({
  assignmentId: "0123abcd",
  cwd,
  dirs: [cwd],
  harness: "agy" as const,
  effort: "xhigh" as const,
});

async function startRun(
  runs: Awaited<ReturnType<typeof setup>>["runs"],
  fake: ReturnType<typeof fakeExecute>,
  cwd = "/work/a",
  sessionId = "s-1",
  resume?: (
    sessionId: string,
  ) => ((signal: AbortSignal, onUpdate: (p: unknown) => void) => Promise<ToolResult>) | undefined,
) {
  const index = fake.attempts.length;
  const started = runs.start({
    ...input(cwd),
    execute: fake.execute,
    ...(resume ? { resume } : {}),
  });
  await vi.waitFor(() => expect(fake.attempts.length).toBe(index + 1));
  const proxy = await launch(fake.attempts[index], { sessionId, pgid: 4242 + index });
  const result = await started;
  return { result, attempt: fake.attempts[index], received: proxy.received, proxy: proxy.proxy! };
}

const runIdOf = (result: ToolResult) => /\b(run-\d+)\b/.exec(result.content[0].text)?.[1];

test("two runs can be active at once, each with its own run id", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const one = await startRun(runs, fake, "/work/a", "s-1");
  const two = await startRun(runs, fake, "/work/b", "s-2");
  expect(runIdOf(one.result)).toBe("run-1");
  expect(runIdOf(two.result)).toBe("run-2");
  expect(runs.active).toBe(true);
  one.attempt.resolve();
  two.attempt.resolve();
});

test("a start at max_runs is refused and names the active runs", async () => {
  const { runs } = await setup({ maxRuns: 1 });
  const fake = fakeExecute();
  const one = await startRun(runs, fake);
  await expect(runs.start({ ...input(), execute: fake.execute })).rejects.toThrow(
    /delegate\.max_runs.*run-1|run-1.*delegate\.max_runs/,
  );
  expect(fake.attempts).toHaveLength(1);
  one.attempt.resolve();
});

test("the run's effort is set while its harness launches and cleared after", async () => {
  const { pi, runs } = await setup();
  const fake = fakeExecute();
  const { attempt } = await startRun(runs, fake);
  expect(attempt.env.effort).toBe("xhigh");
  expect(process.env.BATTUTA_DELEGATE_EFFORT).toBeUndefined();
  expect(pi.appendEntry).toHaveBeenCalledWith(
    "delegate-run",
    expect.objectContaining({ sessionId: "s-1", harness: "agy", state: "running" }),
  );
  attempt.resolve();
});

test("concurrent starts each get their own token and dirs", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const first = runs.start({ ...input("/work/a"), execute: fake.execute });
  const second = runs.start({ ...input("/work/b"), execute: fake.execute });
  await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
  // The second package call waits until the first harness has launched.
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(fake.attempts).toHaveLength(1);
  await launch(fake.attempts[0], { sessionId: "s-1" });
  await vi.waitFor(() => expect(fake.attempts).toHaveLength(2));
  await launch(fake.attempts[1], { sessionId: "s-2" });
  await Promise.all([first, second]);
  const [a, b] = fake.attempts;
  expect(a.env.token).not.toBe(b.env.token);
  expect(a.env.dirs).toEqual(["/work/a"]);
  expect(b.env.dirs).toEqual(["/work/b"]);
  a.resolve();
  b.resolve();
});

test("a run refused before launch releases the start lock", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const refused = runs.start({ ...input(), execute: fake.execute });
  await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
  fake.attempts[0].reject(new Error("delegate is at capacity"));
  await expect(refused).rejects.toThrow("delegate is at capacity");
  const next = await startRun(runs, fake);
  expect(runIdOf(next.result)).toBeDefined();
  next.attempt.resolve();
});

test("a run with no launched by startWaitMs is aborted and fails", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const { runs } = await setup();
  const fake = fakeExecute();
  const started = runs.start({ ...input(), execute: fake.execute });
  const outcome = expect(started).rejects.toThrow(/did not launch/);
  await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
  await vi.advanceTimersByTimeAsync(30_000);
  await outcome;
  expect(fake.attempts[0].signal.aborted).toBe(true);
  expect(runs.active).toBe(false);
});

test("messages reach the run whose token sent them", async () => {
  const { runs, pi } = await setup();
  const fake = fakeExecute();
  const one = await startRun(runs, fake, "/work/a", "s-1");
  const two = await startRun(runs, fake, "/work/b", "s-2");
  two.proxy.send({ type: "request", id: "r-2", kind: "question", questions: [] });
  await vi.waitFor(() => expect(pi.sendMessage).toHaveBeenCalled());
  expect(runs.status("run-2")).toContain("r-2");
  expect(runs.status("run-1")).not.toContain("r-2");
  one.attempt.resolve();
  two.attempt.resolve();
});

test("reply by requestId finds its run", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const one = await startRun(runs, fake, "/work/a", "s-1");
  const two = await startRun(runs, fake, "/work/b", "s-2");
  two.proxy.send({ type: "request", id: "r-2", kind: "question", questions: [] });
  await vi.waitFor(() => expect(runs.status("run-2")).toContain("r-2"));
  runs.reply({ requestId: "r-2", text: "yes" });
  await vi.waitFor(() =>
    expect(two.received).toEqual([{ type: "answer", id: "r-2", allow: true, text: "yes" }]),
  );
  expect(one.received).toEqual([]);
  one.attempt.resolve();
  two.attempt.resolve();
});

test("guidance without runId is refused when two runs are active", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const one = await startRun(runs, fake, "/work/a", "s-1");
  const two = await startRun(runs, fake, "/work/b", "s-2");
  expect(() => runs.reply({ text: "hint" })).toThrow(/runId/);
  runs.reply({ text: "hint", runId: "run-1" });
  await vi.waitFor(() => expect(one.received).toEqual([{ type: "guide", text: "hint" }]));
  one.attempt.resolve();
  two.attempt.resolve();
});

test("status without runId lists every run", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const one = await startRun(runs, fake, "/work/a", "s-1");
  const two = await startRun(runs, fake, "/work/b", "s-2");
  const status = runs.status();
  expect(status).toContain("run-1");
  expect(status).toContain("run-2");
  one.attempt.resolve();
  two.attempt.resolve();
});

test("stop without runId stops every run", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const one = await startRun(runs, fake, "/work/a", "s-1");
  const two = await startRun(runs, fake, "/work/b", "s-2");
  const stopping = runs.stop();
  await vi.waitFor(() => {
    expect(one.received).toEqual([{ type: "stop" }]);
    expect(two.received).toEqual([{ type: "stop" }]);
  });
  one.attempt.reject(new Error("stopped"));
  two.attempt.reject(new Error("stopped"));
  await stopping;
  expect(runs.active).toBe(false);
});

test("the interrupted notice lists every unfinished session", () => {
  const record = (data: object) => ({ type: "custom", customType: "delegate-run", data });
  const notice = interruptedNotice({
    sessionManager: {
      getEntries: () => [
        record({
          sessionId: "s-a",
          assignment_id: "0123abcd",
          cwd: "/a",
          harness: "claude",
          state: "running",
        }),
        record({
          sessionId: "s-b",
          assignment_id: "0123abcd",
          cwd: "/b",
          harness: "claude",
          state: "running",
        }),
        record({
          sessionId: "s-c",
          assignment_id: "0123abcd",
          cwd: "/c",
          harness: "claude",
          state: "running",
        }),
        record({ sessionId: "s-c", state: "finished" }),
      ],
    },
  } as never);
  expect(notice).toContain("s-a");
  expect(notice).toContain("s-b");
  expect(notice).not.toContain("s-c");
});

test("delegate_stop sends stop, then kills the group and aborts when the run has not settled within 10 s", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const { attempt, received } = await startRun(runs, fake);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const stopping = runs.stop("run-1");
  await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
  expect(signalGroup).not.toHaveBeenCalledWith(4242, "SIGKILL");
  await vi.advanceTimersByTimeAsync(10_000);
  await stopping;
  expect(signalGroup).toHaveBeenCalledWith(4242, "SIGKILL");
  expect(attempt.signal.aborted).toBe(true);
  expect(waitGroupGone).toHaveBeenCalledWith(4242, 5_000);
});

test("a run with no proxy is asked to stop with SIGTERM to its group", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const { runs } = await setup();
  const fake = fakeExecute();
  const started = runs.start({ ...input(), execute: fake.execute });
  await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
  await launch(fake.attempts[0], { proxy: false });
  // The start lock is released, and the run env cleared, once the worker has the launched group.
  await vi.waitFor(() => expect(process.env.BATTUTA_DELEGATE_TOKEN).toBeUndefined());
  await vi.advanceTimersByTimeAsync(30_000);
  await started;
  const stopping = runs.stop();
  await vi.waitFor(() => expect(signalGroup).toHaveBeenCalledWith(4242, "SIGTERM"));
  fake.attempts[0].reject(new Error("terminated"));
  await stopping;
});

test("reaps the process group after any attempt settles", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const { attempt } = await startRun(runs, fake);
  attempt.reject(new Error("harness timed out after 1200000ms"));
  await vi.waitFor(() => expect(signalGroup).toHaveBeenCalledWith(4242, "SIGKILL"));
});

test("a group still alive after a graceful stop is killed", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const { attempt, received } = await startRun(runs, fake);
  vi.mocked(groupAlive).mockReturnValue(true);
  const stopping = runs.stop("run-1");
  await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
  attempt.resolve();
  await stopping;
  expect(signalGroup).toHaveBeenCalledWith(4242, "SIGKILL");
  vi.mocked(groupAlive).mockReturnValue(false);
});

test("session shutdown kills every run's group", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  await startRun(runs, fake, "/work/a", "s-1");
  await startRun(runs, fake, "/work/b", "s-2");
  await runs.close();
  expect(signalGroup).toHaveBeenCalledWith(4242, "SIGKILL");
  expect(signalGroup).toHaveBeenCalledWith(4243, "SIGKILL");
  expect(fake.attempts.every((attempt) => attempt.signal.aborted)).toBe(true);
});

describe("inactivity", () => {
  const LIMIT = 300_000;

  /** A watched run under fake timers, with a resume that starts the next package call. */
  async function watched() {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { runs, pi } = await setup();
    const fake = fakeExecute();
    const resume = vi.fn((_sessionId: string) => fake.execute);
    const first = await startRun(runs, fake, "/work/a", "s-1", resume);
    return { runs, pi, fake, resume, ...first };
  }

  const turns = (pi: { sendMessage: ReturnType<typeof vi.fn> }) =>
    pi.sendMessage.mock.calls.filter((call) => (call[1] as { triggerTurn: boolean }).triggerTurn);

  test("activity keeps a run alive past the limit", async () => {
    const { attempt, received } = await watched();
    for (let minute = 0; minute < 20; minute++) {
      attempt.onUpdate({ content: [{ type: "text", text: `step ${minute}` }] });
      await vi.advanceTimersByTimeAsync(60_000);
    }
    expect(received).toEqual([]);
    attempt.resolve();
  });

  test("the clock fires at the limit after the last activity", async () => {
    const { attempt, received } = await watched();
    attempt.onUpdate({ content: [{ type: "text", text: "working" }] });
    await vi.advanceTimersByTimeAsync(LIMIT - 1);
    expect(received).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    attempt.resolve();
  });

  test("a pending request pauses the clock", async () => {
    const { runs, attempt, proxy, received } = await watched();
    proxy.send({ type: "request", id: "r-1", kind: "question", questions: [] });
    await vi.waitFor(() => expect(runs.status()).toContain("r-1"));
    await vi.advanceTimersByTimeAsync(4 * LIMIT);
    expect(received).toEqual([]);
    attempt.resolve();
  });

  test("answering it restarts the clock", async () => {
    const { runs, attempt, proxy, received } = await watched();
    proxy.send({ type: "request", id: "r-1", kind: "question", questions: [] });
    await vi.waitFor(() => expect(runs.status()).toContain("r-1"));
    await vi.advanceTimersByTimeAsync(2 * LIMIT);
    runs.reply({ requestId: "r-1", text: "yes" });
    await vi.advanceTimersByTimeAsync(LIMIT - 1_000);
    expect(received).toEqual([{ type: "answer", id: "r-1", allow: true, text: "yes" }]);
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received.at(-1)).toEqual({ type: "stop" }));
    attempt.resolve();
  });

  test("a stall halts the run and resumes its session once, without starting a worker turn", async () => {
    const { pi, fake, resume, attempt, received } = await watched();
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    attempt.reject(new Error("interrupted"));
    await vi.waitFor(() => expect(fake.attempts).toHaveLength(2));
    expect(resume).toHaveBeenCalledExactlyOnceWith("s-1");
    expect(waitGroupGone).toHaveBeenCalledWith(4242, 5_000);
    await launch(fake.attempts[1], { pgid: 5151 });
    expect(turns(pi)).toEqual([]);
    expect(pi.sendMessage).toHaveBeenCalledWith(
      expect.objectContaining({ customType: "delegate-run" }),
      { triggerTurn: false },
    );
    fake.attempts[1].resolve("all done");
    await vi.waitFor(() => expect(turns(pi)).toHaveLength(1));
    expect((turns(pi)[0][0] as { content: string }).content).toContain("all done");
  });

  test("a resumed run that stalls again fails with a turn-starting message, and no third run starts", async () => {
    const { runs, pi, fake, resume, attempt, received } = await watched();
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    attempt.reject(new Error("interrupted"));
    await vi.waitFor(() => expect(fake.attempts).toHaveLength(2));
    const second = await launch(fake.attempts[1], { pgid: 5151, sessionId: "s-2" });
    // The worker has read the resumed proxy's messages.
    await vi.waitFor(() => expect(runs.status()).toContain("s-2"));
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(second.received).toEqual([{ type: "stop" }]));
    fake.attempts[1].reject(new Error("interrupted"));
    await vi.waitFor(() => expect(turns(pi)).toHaveLength(1));
    expect(resume).toHaveBeenCalledTimes(1);
    expect(fake.attempts).toHaveLength(2);
  });

  test("no session id means no replacement", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { runs, pi } = await setup();
    const fake = fakeExecute();
    const resume = vi.fn((_sessionId: string) => fake.execute);
    const started = runs.start({ ...input(), execute: fake.execute, resume });
    await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
    const { received } = await launch(fake.attempts[0], { sessionId: "" });
    await vi.waitFor(() => expect(process.env.BATTUTA_DELEGATE_TOKEN).toBeUndefined());
    await vi.advanceTimersByTimeAsync(30_000);
    await started;
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    fake.attempts[0].reject(new Error("interrupted"));
    await vi.waitFor(() => expect(turns(pi)).toHaveLength(1));
    expect(resume).not.toHaveBeenCalled();
  });

  test("a run that finishes during the stall grace keeps its result and is not resumed", async () => {
    const { pi, resume, attempt, received } = await watched();
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    attempt.resolve("finished just in time");
    await vi.waitFor(() => expect(turns(pi)).toHaveLength(1));
    expect((turns(pi)[0][0] as { content: string }).content).toContain("finished just in time");
    expect(resume).not.toHaveBeenCalled();
  });

  test("a group that does not exit means no replacement", async () => {
    const { pi, resume, attempt, received } = await watched();
    vi.mocked(waitGroupGone).mockResolvedValueOnce(false);
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    attempt.reject(new Error("interrupted"));
    await vi.waitFor(() => expect(turns(pi)).toHaveLength(1));
    expect(resume).not.toHaveBeenCalled();
  });

  test.each([
    ["stop(runId)", (runs: Awaited<ReturnType<typeof setup>>["runs"]) => runs.stop("run-1")],
    ["stop()", (runs: Awaited<ReturnType<typeof setup>>["runs"]) => runs.stop()],
    ["close()", (runs: Awaited<ReturnType<typeof setup>>["runs"]) => runs.close()],
  ])("cancellation by %s during the stall halt starts no replacement", async (_name, cancel) => {
    const { runs, resume, attempt, received } = await watched();
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    const cancelling = cancel(runs);
    attempt.reject(new Error("interrupted"));
    await cancelling;
    await vi.advanceTimersByTimeAsync(20_000);
    expect(resume).not.toHaveBeenCalled();
  });

  test("a lost assignment binding means no replacement", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { runs, pi } = await setup();
    const fake = fakeExecute();
    const resume = vi.fn(() => undefined);
    const { attempt, received } = await startRun(runs, fake, "/work/a", "s-1", resume);
    await vi.advanceTimersByTimeAsync(LIMIT);
    await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
    attempt.reject(new Error("interrupted"));
    await vi.waitFor(() => expect(turns(pi)).toHaveLength(1));
    expect(resume).toHaveBeenCalledOnce();
    expect(fake.attempts).toHaveLength(1);
  });

  test("a stall in one run leaves the others running", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { runs } = await setup();
    const fake = fakeExecute();
    const one = await startRun(runs, fake, "/work/a", "s-1");
    const two = await startRun(runs, fake, "/work/b", "s-2");
    for (let minute = 0; minute < 6; minute++) {
      two.attempt.onUpdate({ content: [{ type: "text", text: `step ${minute}` }] });
      await vi.advanceTimersByTimeAsync(60_000);
    }
    await vi.waitFor(() => expect(one.received).toEqual([{ type: "stop" }]));
    expect(two.received).toEqual([]);
    one.attempt.reject(new Error("interrupted"));
    two.attempt.resolve();
  });
});

test("stopping a run before its harness launched aborts it after the grace", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const { runs } = await setup();
  const fake = fakeExecute();
  const started = runs.start({ ...input(), execute: fake.execute }).catch((error: Error) => error);
  await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
  const stopping = runs.stop();
  await vi.advanceTimersByTimeAsync(10_000);
  await stopping;
  expect(fake.attempts[0].signal.aborted).toBe(true);
  expect(signalGroup).not.toHaveBeenCalled();
  await started;
});

test.each([
  ["stop(runId)", (runs: Awaited<ReturnType<typeof setup>>["runs"]) => runs.stop("run-2")],
  ["close()", (runs: Awaited<ReturnType<typeof setup>>["runs"]) => runs.close()],
])(
  "a run cancelled by %s while queued behind another start never launches",
  async (_name, cancel) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { runs } = await setup();
    const fake = fakeExecute();
    const first = runs.start({ ...input("/work/a"), execute: fake.execute }).catch((e: Error) => e);
    await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
    const second = runs
      .start({ ...input("/work/b"), execute: fake.execute })
      .catch((e: Error) => e);
    await vi.waitFor(() => expect(runs.status()).toContain("run-2"));
    const cancelling = cancel(runs);
    await vi.advanceTimersByTimeAsync(10_000);
    fake.attempts[0].reject(new Error("cancelled"));
    await vi.advanceTimersByTimeAsync(30_000);
    await cancelling;
    await second;
    await first;
    expect(fake.attempts).toHaveLength(1);
  },
);

test("launched from the harness's own connection, or with an unsafe pgid, is ignored", async () => {
  const { runs } = await setup();
  const fake = fakeExecute();
  const started = runs.start({ ...input(), execute: fake.execute });
  await vi.waitFor(() => expect(fake.attempts).toHaveLength(1));
  const { socket, token } = fake.attempts[0].env;
  const forged = await connectChannel(socket, token, "launcher");
  forged.send({ type: "launched", pgid: 1 });
  forged.close();
  const { proxy } = await launch(fake.attempts[0], { pgid: 4242 });
  await started;
  proxy!.send({ type: "launched", pgid: 99 });
  await new Promise((resolve) => setTimeout(resolve, 50));
  const stopping = runs.stop();
  fake.attempts[0].reject(new Error("stopped"));
  await stopping;
  for (const call of vi.mocked(signalGroup).mock.calls) expect(call[0]).toBe(4242);
});

import { afterEach, expect, test, vi } from "vitest";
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
  env: { socket: string; token: string; dirs: string[] };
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
  const launcher = await connectChannel(attempt.env.socket, attempt.env.token);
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

const input = (cwd = "/work/a") => ({ assignmentId: "0123abcd", cwd, dirs: [cwd] });

async function startRun(
  runs: Awaited<ReturnType<typeof setup>>["runs"],
  fake: ReturnType<typeof fakeExecute>,
  cwd = "/work/a",
  sessionId = "s-1",
) {
  const index = fake.attempts.length;
  const started = runs.start({ ...input(cwd), execute: fake.execute });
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
        record({ sessionId: "s-a", assignment_id: "0123abcd", cwd: "/a", state: "running" }),
        record({ sessionId: "s-b", assignment_id: "0123abcd", cwd: "/b", state: "running" }),
        record({ sessionId: "s-c", assignment_id: "0123abcd", cwd: "/c", state: "running" }),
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

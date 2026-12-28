import { randomBytes } from "node:crypto";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Effort, HarnessName } from "./contracts.ts";
import { openChannel, type ChannelServer, type ProxyMessage } from "./delegate-channel.ts";
import { groupAlive, signalGroup, waitGroupGone } from "./process-group.ts";

export const RUN_FINISHED = "run finished; start a new run with sessionId to continue";
const NO_RUN = "No delegated run is active.";

export interface SessionRecord {
  assignment_id: string;
  cwd: string;
  harness: string;
  state: "running" | "finished";
}

/**
 * The harness sessions this Pi session started, from its `delegate-run` entries: the `running` entry carries the
 * assignment, folder and harness, a later `finished` entry only the state.
 */
export function sessionRecords(
  ctx: Pick<ExtensionContext, "sessionManager">,
): Map<string, SessionRecord> {
  const records = new Map<string, SessionRecord>();
  for (const entry of ctx.sessionManager.getEntries()) {
    if (entry.type !== "custom" || entry.customType !== "delegate-run") continue;
    const data = entry.data as Partial<SessionRecord> & { sessionId?: unknown };
    if (typeof data.sessionId !== "string") continue;
    const state = data.state === "finished" ? "finished" : "running";
    const known = records.get(data.sessionId);
    if (
      typeof data.assignment_id === "string" &&
      typeof data.cwd === "string" &&
      typeof data.harness === "string"
    )
      records.set(data.sessionId, {
        assignment_id: data.assignment_id,
        cwd: data.cwd,
        harness: data.harness,
        state,
      });
    else if (known) known.state = state;
  }
  return records;
}

/** A notice for the worker when runs of this session never finished (the worker restarted). */
export function interruptedNotice(
  ctx: Pick<ExtensionContext, "sessionManager">,
): string | undefined {
  const unfinished = [...sessionRecords(ctx)]
    .filter(([, record]) => record.state === "running")
    .map(([sessionId]) => sessionId);
  if (!unfinished.length) return undefined;
  return `Previous delegated runs were interrupted (sessions ${unfinished.join(", ")}); resume one with its sessionId or start a new run.`;
}

/** What a Pi tool returns: the package's result shape. */
export type ToolResult = { content: { type: "text"; text: string }[]; details?: unknown };

/** One call of the package's run tool, under the run's own abort signal. */
export type Execute = (
  signal: AbortSignal,
  onUpdate: (partial: unknown) => void,
) => Promise<ToolResult>;

type Request = Extract<ProxyMessage, { type: "request" }>;
type Outcome = { ok: true; result: ToolResult } | { ok: false; error: unknown };

interface Run {
  id: string;
  /** Authenticates this run's launcher and proxy on the channel. */
  token: string;
  assignmentId: string;
  cwd: string;
  dirs: string[];
  harness: HarnessName;
  model?: string;
  effort: Effort;
  sessionId?: string;
  startedAt: number;
  /** The current attempt's abort signal. */
  controller: AbortController;
  /** The process group the current attempt's harness leads, once its launcher reported it. */
  pgid?: number;
  pending: Map<string, Request>;
  progress?: string;
  inputClosed: boolean;
  stopped: boolean;
  /** The current attempt: one package call. */
  attempt: Promise<Outcome>;
  /** The whole run, across attempts. */
  settled: Promise<Outcome>;
  settle(outcome: Outcome): void;
  /** Last progress update or channel message, for the inactivity clock. */
  lastActivity: number;
  timer?: ReturnType<typeof setTimeout>;
  /** While a stall is being handled, the stopped attempt's end does not end the run. */
  stalling: boolean;
  /** The run was already resumed once after a stall. */
  replaced: boolean;
  /** The package call that resumes this run's session, or undefined when it may no longer resume. */
  resume?: (sessionId: string) => Execute | undefined;
  onLaunched?(): void;
  onStarted?(): void;
}

export interface DelegateRuns {
  /** True while any run is active. */
  readonly active: boolean;
  /**
   * Starts `execute` in the background and resolves once the harness has started (or after a short wait). A run
   * that settles before that returns its result, or throws its error, directly. Throws at the run limit.
   */
  start(run: {
    assignmentId: string;
    cwd: string;
    dirs: string[];
    harness: HarnessName;
    /** The model the run uses, named in its start message and status. */
    model?: string;
    effort: Effort;
    execute: Execute;
    /** How to resume the run's session in a fresh process after a stall. */
    resume?: (sessionId: string) => Execute | undefined;
  }): Promise<ToolResult>;
  reply(params: { text: string; requestId?: string; allow?: boolean; runId?: string }): string;
  /** One run's status, or every run's without an id. */
  status(runId?: string): string;
  /** Stops one run, or every run without an id. */
  stop(runId?: string): Promise<string>;
  close(): Promise<void>;
}

const ENV_KEYS = [
  "BATTUTA_DELEGATE_SOCKET",
  "BATTUTA_DELEGATE_TOKEN",
  "BATTUTA_DELEGATE_DIRS",
  "BATTUTA_DELEGATE_EFFORT",
];

const text = (value: string): ToolResult => ({ content: [{ type: "text", text: value }] });

function textOf(result: unknown): string {
  const content = (result as { content?: { type?: string; text?: string }[] } | undefined)?.content;
  return (content ?? [])
    .flatMap((part) => (part.type === "text" && part.text ? [part.text] : []))
    .join("\n");
}

function describeRequest(runId: string, request: Request): string {
  const how = `Answer with delegate_reply and requestId "${request.id}".`;
  if (request.kind === "question")
    return `Run ${runId} asks (request ${request.id}):\n${JSON.stringify(request.questions, null, 2)}\n${how}`;
  const where = request.path ? ` outside the allowed folders (${request.path})` : "";
  return `Run ${runId} requests permission (request ${request.id}) to use ${request.tool}${where}:\n${JSON.stringify(request.input, null, 2)}\n${how} Set allow to false to deny.`;
}

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

function sleep(ms: number) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const done = new Promise<"timeout">(
    (resolve) => (timer = setTimeout(() => resolve("timeout"), ms)),
  );
  return { done, cancel: () => clearTimeout(timer) };
}

/**
 * This worker's background delegated runs, up to `maxRuns` at once, and the socket their launchers and proxies
 * report to. Questions and permission requests reach the worker as turn-starting messages; so does each result.
 */
export async function createDelegateRuns(
  pi: Pick<ExtensionAPI, "sendMessage" | "appendEntry">,
  {
    maxRuns,
    inactivityMs,
    startWaitMs = 30_000,
    stopGraceMs = 10_000,
    exitWaitMs = 5_000,
  }: {
    maxRuns: number;
    /** A run silent this long is stopped and resumed once. */
    inactivityMs: number;
    startWaitMs?: number;
    stopGraceMs?: number;
    exitWaitMs?: number;
  },
): Promise<DelegateRuns> {
  const runs = new Map<string, Run>();
  let count = 0;
  // Settings reach the package's spawn only through process.env, so one start at a time holds them until its
  // harness has launched (or the call settled); a later start cannot overwrite them first.
  let gate: Promise<unknown> = Promise.resolve();

  const notify = (customType: string, content: string, triggerTurn: boolean) =>
    pi.sendMessage({ customType, content, display: true }, { triggerTurn });

  const byToken = (token: string) => [...runs.values()].find((run) => run.token === token);
  const touch = (run: Run) => (run.lastActivity = Date.now());

  const channel: ChannelServer = await openChannel({
    onMessage(token, message) {
      const run = byToken(token);
      if (!run) return;
      touch(run);
      if (message.type === "launched") {
        // Once per attempt, and never a pgid that would signal every process (1) or the worker's own group (0).
        if (!run.onLaunched || !Number.isInteger(message.pgid) || message.pgid <= 1) return;
        run.pgid = message.pgid;
        run.onLaunched();
        run.onLaunched = undefined;
      } else if (message.type === "started") {
        run.sessionId = message.sessionId;
        pi.appendEntry("delegate-run", {
          sessionId: message.sessionId,
          assignment_id: run.assignmentId,
          cwd: run.cwd,
          harness: run.harness,
          state: "running",
        });
        run.onStarted?.();
      } else if (message.type === "request") {
        run.pending.set(message.id, message);
        notify("delegate-request", describeRequest(run.id, message), true);
      } else if (message.type === "expired") {
        run.pending.delete(message.id);
        notify(
          "delegate-request",
          `Run ${run.id}: request ${message.id} went unanswered for 3 minutes and was denied; the run continues and lists it as an open question.`,
          false,
        );
      } else if (message.type === "closed") run.inputClosed = true;
    },
    onDisconnect() {},
  });

  /** Runs one package call under the start lock, until its harness launched, it settled, or the wait ran out. */
  function launchAttempt(run: Run, execute: Execute) {
    const attempt = gate.then(async () => {
      // Stopped or shut down while it waited for the lock: it never starts.
      if (run.stopped) {
        const outcome: Promise<Outcome> = Promise.resolve({
          ok: false,
          error: new Error(`delegated run ${run.id} was stopped before it started`),
        });
        run.attempt = outcome;
        void outcome.then((settled) => run.settle(settled));
        return { phase: "settled" as const, outcome };
      }
      run.controller = new AbortController();
      run.pgid = undefined;
      // This attempt's own group: a later attempt replaces run.pgid before this one is reaped.
      let pgid: number | undefined;
      const launched = new Promise<"launched">(
        (resolve) =>
          (run.onLaunched = () => {
            pgid = run.pgid;
            resolve("launched");
          }),
      );
      process.env.BATTUTA_DELEGATE_SOCKET = channel.path;
      process.env.BATTUTA_DELEGATE_TOKEN = run.token;
      process.env.BATTUTA_DELEGATE_DIRS = JSON.stringify(run.dirs);
      process.env.BATTUTA_DELEGATE_EFFORT = run.effort;
      const outcome: Promise<Outcome> = Promise.resolve()
        .then(() =>
          execute(run.controller.signal, (partial) => {
            touch(run);
            const latest = textOf(partial);
            if (latest) run.progress = latest.slice(-2000);
          }),
        )
        .then(
          (result) => ({ ok: true as const, result }),
          (error: unknown) => ({ ok: false as const, error }),
        )
        .then((settled) => {
          // The package kills only its direct child, the launcher; whatever the harness left behind goes too.
          // shortcut: signals a pgid just after its leader exited; pid reuse within ms is not guarded, upgrade to
          // pidfd if it bites.
          if (pgid !== undefined) signalGroup(pgid, "SIGKILL");
          return settled;
        });
      run.attempt = outcome;
      void outcome.then((settled) => {
        if (!run.stalling) run.settle(settled);
      });
      const wait = sleep(startWaitMs);
      const phase = await Promise.race([
        launched,
        outcome.then(() => "settled" as const),
        wait.done,
      ]);
      wait.cancel();
      for (const key of ENV_KEYS) delete process.env[key];
      return { phase, outcome };
    });
    gate = attempt.catch(() => undefined);
    return attempt;
  }

  function finish(run: Run) {
    clearTimeout(run.timer);
    channel.revoke(run.token);
    if (run.sessionId)
      pi.appendEntry("delegate-run", { sessionId: run.sessionId, state: "finished" });
    runs.delete(run.id);
  }

  function report(run: Run, settled: Outcome) {
    const session = run.sessionId ? `, session ${run.sessionId}` : "";
    // A stopped run usually exits with an error; it is not a failure of the work.
    if (run.stopped) notify("delegate-run", `Delegated run ${run.id} stopped${session}.`, true);
    else if (settled.ok)
      notify(
        "delegate-run",
        `Delegated run ${run.id} finished${session}:\n\n${textOf(settled.result)}`,
        true,
      );
    else
      notify(
        "delegate-run",
        `Delegated run ${run.id} failed${session}: ${errorText(settled.error)}`,
        true,
      );
  }

  function pick(runId?: string): Run {
    if (runId !== undefined) {
      const run = runs.get(runId);
      if (!run) throw new Error(`no active run ${runId}`);
      return run;
    }
    const all = [...runs.values()];
    if (all.length === 1) return all[0];
    if (!all.length) throw new Error(NO_RUN);
    throw new Error(`several runs are active (${all.map((run) => run.id).join(", ")}); pass runId`);
  }

  const onModel = (run: Run) => (run.model ? `${run.harness} ${run.model}` : run.harness);

  function describe(run: Run): string {
    const minutes = Math.round((Date.now() - run.startedAt) / 60_000);
    const pending = [...run.pending.values()].map(
      (request) => `- ${describeRequest(run.id, request)}`,
    );
    return [
      `Run ${run.id} on ${onModel(run)} in ${run.cwd}, running ${minutes} min, session ${run.sessionId ?? "not reported yet"}.`,
      run.inputClosed ? "Its input is closed: it is finishing and takes no more guidance." : "",
      pending.length ? `Pending requests:\n${pending.join("\n")}` : "No pending requests.",
      run.progress ? `Latest progress:\n${run.progress}` : "No progress reported yet.",
    ]
      .filter(Boolean)
      .join("\n");
  }

  /**
   * Stops the run's current attempt: graceful first (the proxy's stop, or SIGTERM to a harness without one), then
   * after the grace SIGKILL to its group and abort. True once the group is confirmed gone.
   */
  async function halt(run: Run): Promise<boolean> {
    const { pgid, attempt } = run;
    if (!channel.send(run.token, { type: "stop" }) && pgid !== undefined)
      signalGroup(pgid, "SIGTERM");
    const grace = sleep(stopGraceMs);
    const winner = await Promise.race([attempt.then(() => "settled" as const), grace.done]);
    grace.cancel();
    if (pgid === undefined) {
      run.controller.abort();
      await attempt;
      return false;
    }
    if (winner === "timeout" || groupAlive(pgid)) {
      signalGroup(pgid, "SIGKILL");
      run.controller.abort();
    }
    await attempt;
    const gone = await waitGroupGone(pgid, exitWaitMs);
    // A confirmed-dead group is never signalled again, even while a resume waits for the lock.
    if (gone && run.pgid === pgid) run.pgid = undefined;
    return gone;
  }

  /**
   * The inactivity clock: one timer per run, re-armed for the time left since the last activity. A run waiting on
   * the worker (an open request) is not silent.
   */
  function watch(run: Run, ms = inactivityMs) {
    clearTimeout(run.timer);
    run.timer = setTimeout(() => {
      if (!runs.has(run.id) || run.stopped || run.stalling) return;
      if (run.pending.size) {
        touch(run);
        return watch(run);
      }
      const idle = Date.now() - run.lastActivity;
      if (idle < inactivityMs) return watch(run, inactivityMs - idle);
      void stall(run);
    }, ms);
    run.timer.unref?.();
  }

  /** Stops a silent run and resumes its session once in a fresh process, when that is safe. */
  async function stall(run: Run): Promise<void> {
    run.stalling = true;
    const limit = `${Math.round(inactivityMs / 1000)} s`;
    const gone = await halt(run);
    const stopped = await run.attempt;
    // Cancelled meanwhile, or it finished during the grace: its own outcome stands.
    if (run.stopped || stopped.ok) {
      run.stalling = false;
      return run.settle(stopped);
    }
    const sessionId = run.sessionId;
    const next = gone && !run.replaced && sessionId ? run.resume?.(sessionId) : undefined;
    if (!next) {
      const why = !gone
        ? "its processes did not exit after being killed"
        : run.replaced
          ? "it had already been resumed once"
          : !sessionId
            ? "it reported no session to resume"
            : "its assignment is no longer bound to this session";
      run.stalling = false;
      return run.settle({
        ok: false,
        error: new Error(
          `it made no progress for ${limit} and was stopped; it was not resumed because ${why}`,
        ),
      });
    }
    run.replaced = true;
    run.pending.clear();
    run.inputClosed = false;
    notify(
      "delegate-run",
      `Delegated run ${run.id} made no progress for ${limit}; it was stopped and session ${sessionId} resumed in a fresh process.`,
      false,
    );
    run.stalling = false;
    const { phase } = await launchAttempt(run, next);
    if (phase === "timeout") run.controller.abort();
    else if (phase === "launched") {
      touch(run);
      watch(run);
    }
  }

  async function stopRun(run: Run): Promise<void> {
    run.stopped = true;
    await halt(run);
    await run.settled;
  }

  return {
    get active() {
      return runs.size > 0;
    },

    async start({ assignmentId, cwd, dirs, harness, model, effort, execute, resume }) {
      if (runs.size >= maxRuns)
        throw new Error(
          `Delegation cannot start: ${runs.size} runs are active (${[...runs.keys()].join(", ")}), the limit set by delegate.max_runs. Wait for one to finish or stop one.`,
        );
      const run: Run = {
        id: `run-${++count}`,
        token: randomBytes(16).toString("hex"),
        assignmentId,
        cwd,
        dirs,
        harness,
        model,
        effort,
        startedAt: Date.now(),
        controller: new AbortController(),
        pending: new Map(),
        inputClosed: false,
        stopped: false,
        attempt: Promise.resolve({ ok: true, result: text("") }),
        settled: Promise.resolve({ ok: true, result: text("") }),
        settle: () => {},
        lastActivity: Date.now(),
        stalling: false,
        replaced: false,
        ...(resume ? { resume } : {}),
      };
      run.settled = new Promise((resolve) => (run.settle = resolve));
      // Reserved before any wait, so concurrent starts count against the limit.
      runs.set(run.id, run);
      channel.allow(run.token);
      const started = new Promise<"started">(
        (resolve) => (run.onStarted = () => resolve("started")),
      );
      const { phase, outcome } = await launchAttempt(run, execute);
      if (phase === "launched") {
        touch(run);
        watch(run);
      }
      if (phase === "timeout") {
        run.controller.abort();
        await outcome;
        finish(run);
        throw new Error(
          `Delegation did not start: the harness did not launch within ${startWaitMs / 1000} s, so the run was cancelled.`,
        );
      }
      const wait = sleep(startWaitMs);
      const winner =
        phase === "settled"
          ? "settled"
          : await Promise.race([started, outcome.then(() => "settled" as const), wait.done]);
      wait.cancel();
      if (winner === "settled") {
        finish(run);
        const settled = await outcome;
        if (settled.ok) return settled.result;
        throw settled.error;
      }
      void run.settled.then((settled) => {
        finish(run);
        report(run, settled);
      });
      const session = run.sessionId ? `session ${run.sessionId}` : "session id not reported yet";
      return text(
        `Delegated run started as ${run.id} on ${onModel(run)} in ${cwd} (${session}). Questions and the result arrive as messages; use delegate_status, delegate_reply or delegate_stop with runId ${run.id} meanwhile, and end your turn to wait for them.`,
      );
    },

    reply({ text: answer, requestId, allow, runId }) {
      if (requestId !== undefined) {
        // Request ids are UUIDs, so one finds its run without a runId.
        const run =
          runId !== undefined
            ? pick(runId)
            : [...runs.values()].find((candidate) => candidate.pending.has(requestId));
        if (!run?.pending.has(requestId)) throw new Error(`no pending request ${requestId}`);
        touch(run);
        if (
          !channel.send(run.token, {
            type: "answer",
            id: requestId,
            allow: allow ?? true,
            text: answer,
          })
        )
          throw new Error("the delegated run is not connected");
        run.pending.delete(requestId);
        return `Answer sent for request ${requestId}.`;
      }
      const run = pick(runId);
      touch(run);
      if (run.inputClosed) throw new Error(RUN_FINISHED);
      if (!channel.send(run.token, { type: "guide", text: answer }))
        throw new Error("the delegated run is not connected");
      return `Guidance sent to run ${run.id}.`;
    },

    status(runId) {
      if (runId !== undefined) return describe(pick(runId));
      if (!runs.size) return NO_RUN;
      return [...runs.values()].map(describe).join("\n\n");
    },

    async stop(runId) {
      const targets = runId !== undefined ? [pick(runId)] : [...runs.values()];
      if (!targets.length) return NO_RUN;
      await Promise.all(targets.map(stopRun));
      return `Stopped ${targets.map((run) => run.id).join(", ")}.`;
    },

    async close() {
      for (const run of runs.values()) {
        run.stopped = true;
        if (run.pgid !== undefined) signalGroup(run.pgid, "SIGKILL");
        run.controller.abort();
      }
      await channel.close();
    },
  };
}

import {
  type ExtensionAPI,
  type ExtensionCommandContext,
  type ExtensionContext,
} from "@earendil-works/pi-coding-agent";
import { createClient } from "@supabase/supabase-js";
import { homedir } from "node:os";
import { join } from "node:path";
import { Type } from "typebox";
import { sendProgrammaticMail } from "@battuta/agent-mail/transport";
import { createAssignmentClient } from "./client.ts";
import { createAsk, type Ask } from "./ask.ts";
import { describeFailure } from "./errors.ts";
import { createHeartbeat, type Heartbeat } from "./heartbeat.ts";
import { delegationPromptSection } from "./delegation.ts";
import { createCoordinator } from "./coordinator.ts";
import {
  ExecutionResultParameters,
  currentBinding,
  declaresDelegation,
  parseWorkerType,
  type WorkerType,
} from "./contracts.ts";
import { guardWorktreeCommand } from "./worktree-guard.ts";
import { LONG_SLEEP, isLongSleep } from "./sleep-guard.ts";
import { registerProjectDelegate } from "./project-delegate.ts";
import { createNotifier } from "./notify.ts";
import { ensureAssignmentWorkspace, renderEarlierNotes } from "./workspace.ts";
import type {
  AssignmentChange,
  AssignmentClient,
  Coordinator,
  Claimed,
  LifecycleSettings,
  RunTracker,
} from "./types.ts";

const ABORTED = "Execution was aborted before confirmed completion";
const AskParameters = Type.Object({
  objective: Type.String({
    minLength: 1,
    maxLength: 2000,
    description: "The question for the Manager, in one or two sentences.",
  }),
  body: Type.Optional(
    Type.String({ minLength: 1, maxLength: 4000, description: "Context the Manager needs." }),
  ),
  requirements: Type.Array(Type.String({ minLength: 1, maxLength: 4000 }), {
    minItems: 1,
    maxItems: 30,
    description: "What the answer must settle, one item each.",
  }),
});

export default async function worker(pi: ExtensionAPI) {
  let coordinator: Coordinator | undefined, client: AssignmentClient | undefined;
  let db: ReturnType<typeof createClient> | undefined;
  let context: ExtensionContext | undefined, command: ExtensionCommandContext | undefined;
  let stopped = false,
    restored = false;
  let workerType: WorkerType | undefined;
  let settings: LifecycleSettings | undefined,
    heartbeat: Heartbeat | undefined,
    ask: Ask | undefined;
  // The last agent loop's error; a retry that recovers ends with a later agent_end that clears it.
  let lastError: string | undefined;
  // For a failure with no executing assignment: the failed message, the mail it was handling, and the sender.
  type Failed = { provider?: string; model?: string; errorMessage?: string };
  type Source = { id: string; project: string };
  let failed: Failed | undefined, source: Source | undefined;
  let escalate: ((failure: Failed, from?: Source) => Promise<void>) | undefined;
  const escalated = new Map<string, number>();
  // Set once the delegate package loads (last, below); a run in progress keeps the worker busy.
  const delegation: { runs?: RunTracker } = {};
  const RUN_ACTIVE = "a delegated run is still active; wait for its finished message or stop it";
  const diagnostic = (event: string) => console.error(`[assignment-worker] ${event}`);
  const wake = () => {
    if (!stopped && context?.isIdle() && !context.hasPendingMessages())
      pi.sendUserMessage("/worker-next", { expandPromptTemplates: true });
  };
  pi.registerTool({
    name: "report_execution_result",
    label: "Report execution result",
    description:
      "Submit this bound TODO's completed, blocked or held outcome; it is recorded immediately. After completed, the next TODO arrives as a message; a held TODO stays open.",
    parameters: ExecutionResultParameters,
    async execute(_id, value) {
      if (!coordinator || stopped) throw new Error("Worker execution is not available");
      if (delegation.runs?.isRunActive()) throw new Error(RUN_ACTIVE);
      const result = await coordinator.acceptReport(value);
      return { content: [{ type: "text", text: "Report recorded." }], details: result };
    },
  });
  pi.registerTool({
    name: "ask_manager",
    label: "Ask the Manager",
    description:
      "Ask the Manager a question about the bound assignment. The answer arrives as agent mail; continue other work or wait for it.",
    parameters: AskParameters,
    async execute(_id, { objective, body, requirements }, _signal, _onUpdate, ctx) {
      const binding = currentBinding(ctx);
      if (!ask || stopped || !binding) throw new Error("No bound assignment to ask about");
      await ask.ask({
        project: binding.project,
        assignmentId: binding.assignment_id,
        objective,
        body,
        requirements,
      });
      return {
        content: [
          {
            type: "text",
            text: "Question sent to the Manager; continue other work or wait for the answer.",
          },
        ],
        details: {},
      };
    },
  });
  pi.registerCommand("worker-next", {
    description: "Reconcile worker availability without invoking a model",
    async handler(_args, ctx) {
      if (stopped || !coordinator || !ctx.isIdle() || ctx.hasPendingMessages()) return;
      // An idle worker supervising a Claude run is not available: reconciling could replace its session.
      if (delegation.runs?.isRunActive()) return;
      command = ctx;
      if (!restored) {
        const binding = currentBinding(ctx);
        restored = true;
        if (binding) {
          await coordinator.restoreBinding(binding);
          return;
        }
      }
      await coordinator.reconcile("idle");
    },
  });
  pi.on("tool_call", (event, ctx) => {
    if (event.toolName !== "bash" || typeof event.input.command !== "string") return;
    // Pi delivers Claude's requests only after the current tool call, so a long sleep leaves them waiting.
    if (delegation.runs?.isRunActive() && isLongSleep(event.input.command))
      return { block: true, reason: LONG_SLEEP };
    const guard = guardWorktreeCommand(event.input.command, currentBinding(ctx)?.project);
    if (!guard) return;
    if ("block" in guard) return { block: true, reason: guard.block };
    event.input.command = guard.rewrite;
  });
  pi.on("before_agent_start", (event) => {
    // Only bots that install the delegate tool may be told to use it.
    if (!workerType) return;
    const section = delegationPromptSection(
      pi.getAllTools().map((tool) => tool.name),
      settings?.delegate,
      workerType,
    );
    if (section) event.systemPromptOptions.sections["delegation-models"] = section;
  });
  pi.on("session_start", async (event, ctx) => {
    if (client || stopped) return;
    const workerId = process.env.AGENT_ID?.trim();
    if (!workerId) throw new Error("AGENT_ID must identify the worker bot");
    workerType = parseWorkerType(process.env.BATTUTA_WORKER_TYPE);
    context = ctx;
    pi.setActiveTools([
      "codemode",
      "web_search",
      "web_fetch",
      "read",
      "bash",
      "edit",
      "write",
      "grep",
      "find",
      "ls",
      "report_execution_result",
      "ask_manager",
      // Only installed tools activate: `delegate` comes from the general worker's package, not the influencer's.
      "delegate",
      "delegate_modes",
      "delegate_reply",
      "delegate_status",
      "delegate_stop",
      "send_agent_message",
      "reply_agent_message",
      "mcp__assignments__list_assignments",
      "mcp__assignments__get_assignment",
      "mcp__assignments__prepare_notes",
      "mcp__assignments__locate_notes",
    ]);
    const supabaseUrl = process.env.SUPABASE_URL ?? "",
      secretKey = process.env.SUPABASE_SECRET_KEY ?? "";
    client = await createAssignmentClient({ supabaseUrl, secretKey });
    if (stopped) {
      await client.close();
      return;
    }
    try {
      settings = await client.settings();
    } catch (error) {
      throw new Error(
        `Lifecycle settings unavailable: ${error instanceof Error ? error.message : String(error)}`,
        { cause: error },
      );
    }
    db = createClient(supabaseUrl, secretKey, {
      auth: { persistSession: false, autoRefreshToken: false },
    });
    const mail = db;
    const assignments = client;
    const conversationId = ctx.sessionManager.getSessionId();
    const manager = settings.roles.manager;
    escalate = async (failure, from) => {
      const error = failure.errorMessage?.trim().slice(0, 1000) || "no error text";
      // One per failure signature and three in total per ten minutes.
      const now = Date.now();
      for (const [key, at] of escalated) if (now - at >= 600_000) escalated.delete(key);
      if (escalated.has(from?.id ?? error) || escalated.size >= 3) return;
      escalated.set(from?.id ?? error, now);
      try {
        await sendProgrammaticMail(mail, {
          senderRole: workerId,
          recipientRole: manager,
          conversationId,
          content: {
            project: from?.project ?? "battuta",
            objective: `A ${workerId} turn failed after retries with no executing assignment.`,
            body: `provider: ${failure.provider ?? "unknown"}\nmodel: ${failure.model ?? "unknown"}\nerror: ${error}\nsource message: ${from?.id ?? "none"}\ntime: ${new Date(now).toISOString()}`,
          },
        });
      } catch (cause) {
        diagnostic(`Failure escalation to the Manager failed: ${String(cause)}`);
      }
    };
    const notifier = createNotifier({
      client: mail,
      conversationId,
      senderName: workerId,
      managerName: manager,
      appendEntry: (kind, data) => pi.appendEntry(kind, data),
    });
    ask = createAsk({
      send: (message) =>
        sendProgrammaticMail(mail, {
          senderRole: workerId,
          recipientRole: manager,
          conversationId,
          ...message,
        }),
      chaseAfterMs: settings.ask.chase_after * 1000,
      chase: settings.messages.ask_chase,
      worker: workerId,
      diagnostics: diagnostic,
    });
    heartbeat = createHeartbeat({
      renew: (claim) => assignments.renew(claim),
      intervalMs: settings.heartbeat.interval * 1000,
      onLost: (reason) => void coordinator?.leaseLost(reason),
      diagnostics: diagnostic,
    });
    coordinator = createCoordinator({
      workerId,
      workerType,
      conversationId,
      settings,
      assignments: client,
      notify: notifier,
      diagnostics: diagnostic,
      asks: ask,
      // Read on each event: the delegate runs are registered after this coordinator is created.
      runs: {
        isRunActive: () => delegation.runs?.isRunActive() ?? false,
        stop: () => delegation.runs?.stop() ?? Promise.resolve(),
      },
      sessions: {
        prepareWorkspace: (target) =>
          ensureAssignmentWorkspace(join(homedir(), ".battuta"), target),
        isIdle: () => context?.isIdle() ?? false,
        hasPendingMessages: () => context?.hasPendingMessages() ?? true,
        appendEntry: (kind, data) => pi.appendEntry(kind, data),
        abort: () => context?.abort(),
        remind(text) {
          if (stopped) return;
          pi.sendMessage(
            { customType: "assignment-reminder", content: text, display: true },
            { triggerTurn: true, deliverAs: "followUp" },
          );
        },
        async openAssignmentSession(detail: Claimed) {
          if (!command) throw new Error("Session replacement requires command context");
          const earlier_notes = await renderEarlierNotes(
            join(homedir(), ".battuta", "projects"),
            detail.earlierNotes,
          );
          const binding = {
            project: detail.assignment.project,
            assignment_id: detail.assignment.id,
            claimed_at: detail.assignment.claimed_at!,
            claimed_by: detail.assignment.claimed_by,
            difficulty: detail.assignment.difficulty,
            session_file: "",
            ...(earlier_notes && { earlier_notes }),
          };
          const originalCwd = command.cwd;
          pi.appendEntry("assignment-handoff", binding);
          const result = await command.newSession({
            setup: (manager) => {
              manager.appendCustomEntry("assignment-binding", binding);
              return Promise.resolve();
            },
            withSession: async (fresh) => {
              if (fresh.cwd !== originalCwd)
                throw new Error("Worker cwd changed during replacement");
              await fresh.sendUserMessage("/worker-next", { expandPromptTemplates: true });
            },
          });
          if (result.cancelled) throw new Error("Assignment conversation replacement cancelled");
          return binding;
        },
        runTodo(binding, todo, detail, workspace) {
          if (stopped) throw new Error("Worker session was disposed");
          pi.sendMessage(
            {
              customType: "assignment-todo",
              content: JSON.stringify({
                assignment: detail.assignment,
                todos: detail.todos,
                current_todo: todo,
                workspace,
                ...(binding.earlier_notes && { earlier_notes: binding.earlier_notes }),
              }),
              display: true,
            },
            { triggerTurn: true, deliverAs: "followUp" },
          );
        },
      },
    });
    let boundId: string | undefined;
    coordinator.on("bound", (binding) => {
      boundId = binding.assignment_id;
      heartbeat?.start(binding);
    });
    coordinator.on("unbound", () => {
      boundId = undefined;
      heartbeat?.stop();
      ask?.cancel();
    });
    const live = coordinator;
    db.channel(`assignments-${ctx.sessionManager.getSessionId()}`)
      .on(
        "postgres_changes",
        { event: "*", schema: "public", table: "assignments" },
        ({ new: row }: { new: Partial<AssignmentChange> }) => {
          if (typeof row?.id !== "string" || typeof row.status !== "string") return;
          if (row.id === boundId) void live.assignmentChanged(row as AssignmentChange);
          // Only new, reactivated or newly unlocking (a finished prerequisite) work can be claimed.
          else if (row.status === "active" || row.status === "done") wake();
        },
      )
      .subscribe((state: string) => {
        if (state === "SUBSCRIBED") wake();
        else if (state === "CHANNEL_ERROR" || state === "TIMED_OUT")
          diagnostic(
            "Assignment change stream unavailable; the lease heartbeat remains the fallback",
          );
      });
    // A live replacement restores through its command before reconciling another assignment.
    if (event.reason !== "new") wake();
  });
  pi.on("message_start", (event) => {
    const message = event.message;
    if (message.role !== "custom" || message.customType !== "agent-mail" || !settings) return;
    if (typeof message.content !== "string") return;
    try {
      const mail = JSON.parse(message.content) as {
        sender?: unknown;
        message_ref?: { conversation_id: string; id: string };
        content?: { project: string };
      };
      if (mail.sender === settings.roles.manager) {
        ask?.answered();
        void coordinator?.managerMailArrived();
      }
      if (mail.message_ref && mail.content)
        source = {
          id: `${mail.message_ref.conversation_id}:${mail.message_ref.id}`,
          project: mail.content.project,
        };
    } catch {
      // Malformed mail is the agent-mail extension's concern; it never ends a wait.
    }
  });
  pi.on("agent_end", (event) => {
    const last = [...event.messages].reverse().find((message) => message.role === "assistant");
    const stop = last && "stopReason" in last ? last.stopReason : undefined;
    lastError =
      stop === "error"
        ? describeFailure("errorMessage" in last! ? last.errorMessage : undefined)
        : stop === "aborted"
          ? ABORTED
          : undefined;
    failed = stop === "error" ? last : undefined;
  });
  pi.on("agent_settled", async (event, ctx) => {
    context = ctx;
    const failure = event.aborted ? ABORTED : lastError;
    const unreported = event.aborted ? undefined : failed;
    const from = source;
    lastError = failed = source = undefined;
    if (!failure) await coordinator?.agentIdle();
    // An executing assignment reports by blocking; otherwise mail is the only way upstream.
    else if (!(await coordinator?.agentFailed(failure)) && unreported)
      await escalate?.(unreported, from);
    wake();
  });
  const shutdown = () => {
    heartbeat?.stop();
    ask?.cancel();
    const binding = context ? currentBinding(context) : undefined;
    if (binding) pi.appendEntry("assignment-shutdown", { assignment_id: binding.assignment_id });
  };
  process.once("SIGTERM", shutdown);
  process.once("SIGINT", shutdown);
  pi.on("session_shutdown", async () => {
    if (stopped) return;
    stopped = true;
    process.off("SIGTERM", shutdown);
    process.off("SIGINT", shutdown);
    try {
      shutdown();
    } catch (error) {
      diagnostic(`Shutdown entry failed: ${String(error)}`);
    }
    await coordinator?.stop();
    await db?.removeAllChannels();
    await client?.close();
  });
  // Last: everything above registers synchronously, and loading the delegate package awaits.
  delegation.runs = await registerProjectDelegate(pi, {
    // Pi runs in the bot profile and installs its project packages under <cwd>/.pi/npm; this file's own path is
    // no guide, since a source profile links it from the checkout.
    profileDir: join(process.cwd(), ".pi"),
    projectsRoot: join(homedir(), ".battuta", "projects"),
    log: diagnostic,
    // The session_start handler above has loaded the settings by the time the delegate's own handler runs.
    limits: () =>
      settings && {
        maxRuns: settings.delegate.max_runs,
        inactivityMs: settings.delegate.inactivity_timeout * 1000,
      },
    delegate: () => settings && workerType && { settings: settings.delegate, workerType },
    // Read from the environment: the settings load later, but the worker type is already known here.
    declaresDelegation: declaresDelegation(process.env.BATTUTA_WORKER_TYPE),
  });
}

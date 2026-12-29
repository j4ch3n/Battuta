import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import worker from "../index.ts";
import { detail, settings } from "./fixtures.ts";

const backend = vi.hoisted(() => ({
  list: vi.fn(),
  claim: vi.fn(),
  close: vi.fn(),
  remove: vi.fn(),
  subscribe: vi.fn<(callback: (state: string) => void) => void>(),
  get: vi.fn(),
  start: vi.fn(),
  record: vi.fn(),
  block: vi.fn(),
  renew: vi.fn(),
  settings: vi.fn(),
  on: vi.fn(),
  mail: vi.fn(),
}));
vi.mock("@battuta/agent-mail/transport", () => ({
  sendProgrammaticMail: backend.mail,
  UncertainWriteError: class extends Error {},
}));
vi.mock("../client.ts", () => ({
  createAssignmentClient: vi.fn(() =>
    Promise.resolve({
      list: backend.list,
      claim: backend.claim,
      close: backend.close,
      get: backend.get,
      start: backend.start,
      record: backend.record,
      block: backend.block,
      renew: backend.renew,
      settings: backend.settings,
    }),
  ),
  AssignmentRefusalError: class extends Error {},
  UncertainAssignmentWriteError: class extends Error {},
  blockAndInspect: async (
    client: { block: (input: unknown) => Promise<unknown>; get: () => Promise<unknown> },
    claim: object,
    blocker: string,
  ) => {
    await client.block({ ...claim, blocker });
    return client.get();
  },
}));
vi.mock("@supabase/supabase-js", () => ({
  createClient: () => ({
    channel: () => ({
      on(...args: unknown[]) {
        backend.on(...args);
        return this;
      },
      subscribe: backend.subscribe,
    }),
    removeAllChannels: backend.remove,
  }),
}));
const delegate = vi.hoisted(() => ({ active: false }));
vi.mock("../project-delegate.ts", () => ({
  registerProjectDelegate: vi.fn(() =>
    Promise.resolve({ isRunActive: () => delegate.active, stop: () => Promise.resolve() }),
  ),
}));
vi.mock("../workspace.ts", () => ({
  ensureAssignmentWorkspace: vi.fn(() =>
    Promise.resolve({
      directory: "/private/assignment",
      notePath: "/private/assignment/note.md",
    }),
  ),
}));
beforeEach(() => {
  backend.settings.mockResolvedValue(settings());
  backend.renew.mockResolvedValue({ ok: true });
  backend.mail.mockResolvedValue({
    conversation_id: "11111111-1111-4111-8111-111111111111",
    id: "aaaaaaaaaaaa",
  });
  vi.stubEnv("AGENT_ID", "worker-1");
  vi.stubEnv("BATTUTA_WORKER_TYPE", "coder");
});
afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
  vi.unstubAllEnvs();
});
test.each(["worker-1", "worker-2"])(
  "configured bot %s claims work and owns its lifecycle",
  async (workerId) => {
    vi.useFakeTimers();
    vi.stubEnv("AGENT_ID", workerId);
    backend.list.mockResolvedValue({ ok: true, assignments: [] });
    const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => Promise<void>>();
    const sendUserMessage = vi.fn();
    const sendMessage = vi.fn();
    const tools = new Map<
      string,
      { execute: (id: string, args: Record<string, unknown>) => Promise<unknown> }
    >();
    let next: (_args: string, ctx: ExtensionContext) => Promise<void>;
    await worker({
      on: (name: string, fn: unknown) => handlers.set(name, fn as never),
      registerTool: (tool: { name: string; execute: never }) => tools.set(tool.name, tool),
      sendMessage,
      appendEntry: vi.fn(),
      registerCommand: (_name: string, options: { handler: typeof next }) => {
        next = options.handler;
      },
      sendUserMessage,
      setActiveTools: vi.fn(),
    } as unknown as ExtensionAPI);
    expect(backend.subscribe).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
    const ctx = {
      isIdle: () => true,
      hasPendingMessages: () => false,
      cwd: "/private/worker",
      newSession: vi.fn(() => Promise.resolve({ cancelled: false })),
      sessionManager: { getEntries: () => [], getSessionId: () => crypto.randomUUID() },
    } as unknown as ExtensionContext;
    vi.stubEnv("SUPABASE_URL", "http://127.0.0.1:54321");
    vi.stubEnv("SUPABASE_SECRET_KEY", "local-test-key");
    await handlers.get("session_start")!({ reason: "startup" }, ctx);
    expect(backend.subscribe).toHaveBeenCalledTimes(1);
    expect(backend.on).toHaveBeenCalledWith(
      "postgres_changes",
      { event: "*", schema: "public", table: "assignments" },
      expect.any(Function),
    );
    expect(vi.getTimerCount()).toBe(0);
    expect(sendUserMessage).toHaveBeenCalledWith("/worker-next", { expandPromptTemplates: true });
    await next!("", ctx);
    expect(backend.list).toHaveBeenCalledTimes(1);
    expect(tools.has("register_worker_abilities")).toBe(false);
    expect(sendMessage).not.toHaveBeenCalled();
    const row = detail();
    backend.list.mockResolvedValue({ ok: true, assignments: [row.assignment] });
    backend.claim.mockResolvedValue({
      ...row,
      assignment: {
        ...row.assignment,
        status: "in_process",
        claimed_at: "2026-11-05T12:00:00Z",
        claimed_by: workerId,
      },
    });
    backend.get.mockResolvedValue({
      ...row,
      assignment: {
        ...row.assignment,
        status: "in_process",
        claimed_at: "2026-11-05T12:00:00Z",
        claimed_by: workerId,
      },
    });
    const change = backend.on.mock.calls[0][2] as (event: unknown) => void;
    change({ new: { id: row.assignment.id, status: "active" } });
    await next!("", ctx);
    expect(backend.claim).toHaveBeenCalledWith({
      project: row.assignment.project,
      assignment_id: row.assignment.id,
      claimed_by: workerId,
      worker_type: "coder",
      conversation_id: expect.any(String) as string,
    });
    // No polling: nothing wakes the worker until the stream reconnects.
    await vi.advanceTimersByTimeAsync(60000);
    expect(sendUserMessage).toHaveBeenCalledTimes(2);
    backend.subscribe.mock.calls[0][0]("SUBSCRIBED");
    expect(sendUserMessage).toHaveBeenCalledTimes(3);
    await handlers.get("session_shutdown")!({}, ctx);
    await handlers.get("session_shutdown")!({}, ctx);
    expect(vi.getTimerCount()).toBe(0);
    expect(backend.close).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(60000);
    expect(sendUserMessage).toHaveBeenCalledTimes(3);
    expect(sendMessage).not.toHaveBeenCalled();
    vi.unstubAllEnvs();
  },
);

test.each([undefined, "", " "])(
  "refuses startup without a valid configured bot ID: %j",
  async (name) => {
    vi.useFakeTimers();
    vi.stubEnv("AGENT_ID", name);
    const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => Promise<void>>();
    await worker({
      on: (event: string, handler: never) => handlers.set(event, handler),
      registerTool: vi.fn(),
      registerCommand: vi.fn(),
      setActiveTools: vi.fn(),
      sendUserMessage: vi.fn(),
    } as unknown as ExtensionAPI);
    const ctx = {
      isIdle: () => true,
      hasPendingMessages: () => false,
      sessionManager: { getSessionId: () => "11111111-1111-4111-8111-111111111111" },
    } as unknown as ExtensionContext;
    const result = await handlers.get("session_start")!({}, ctx).catch((error: unknown) => error);
    await handlers.get("session_shutdown")!({}, ctx);
    expect(result).toBeInstanceOf(Error);
    expect((result as Error).message).toContain("AGENT_ID");
    expect(backend.subscribe).not.toHaveBeenCalled();
  },
);

async function promptSections(toolNames: string[]) {
  backend.list.mockResolvedValue({ ok: true, assignments: [] });
  const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => unknown>();
  await worker({
    on: (event: string, handler: never) => handlers.set(event, handler),
    registerTool: vi.fn(),
    registerCommand: vi.fn(),
    setActiveTools: vi.fn(),
    sendUserMessage: vi.fn(),
    appendEntry: vi.fn(),
    getAllTools: () => toolNames.map((name) => ({ name })),
  } as unknown as ExtensionAPI);
  const ctx = {
    isIdle: () => false,
    hasPendingMessages: () => false,
    sessionManager: { getEntries: () => [], getSessionId: () => crypto.randomUUID() },
  } as unknown as ExtensionContext;
  await handlers.get("session_start")!({ reason: "startup" }, ctx);
  const event = { systemPromptOptions: { sections: {} as Record<string, string> } };
  await handlers.get("before_agent_start")!(event, ctx);
  await handlers.get("session_shutdown")!({}, ctx);
  return event.systemPromptOptions.sections;
}

test("a bot with the delegate tool gets its worker type's delegation models in its prompt", async () => {
  const section = (await promptSections(["delegate"]))["delegation-models"];
  for (const row of Object.values(settings().delegate.models.coder!))
    expect(section).toContain(row.model);
});

test("a bot without the delegate tool gets no delegation section", async () => {
  expect(await promptSections(["read"])).not.toHaveProperty("delegation-models");
});

test("a bound native extension dispatches its TODO through Pi without a host sender", async () => {
  vi.useFakeTimers();
  const row = detail();
  row.assignment.status = "in_process";
  row.assignment.claimed_at = "2026-11-05T12:00:00Z";
  backend.get.mockResolvedValue(row);
  backend.start.mockResolvedValue({
    ok: true,
    assignment: row.assignment,
    todo: { ...row.todos[0], status: "in_progress" },
  });
  const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => Promise<void>>();
  const sendMessage = vi.fn();
  const tools = new Map<
    string,
    { execute: (id: string, args: Record<string, unknown>) => Promise<unknown> }
  >();
  const setActiveTools = vi.fn();
  let next: (_args: string, ctx: ExtensionContext) => Promise<void>;
  await worker({
    on: (name: string, fn: unknown) => handlers.set(name, fn as never),
    registerTool: (tool: { name: string; execute: never }) => tools.set(tool.name, tool),
    registerCommand: (_name: string, options: { handler: typeof next }) => {
      next = options.handler;
    },
    appendEntry: vi.fn(),
    sendMessage,
    sendUserMessage: vi.fn(),
    setActiveTools,
  } as unknown as ExtensionAPI);
  const ctx = {
    isIdle: () => true,
    hasPendingMessages: () => false,
    sessionManager: {
      getEntries: () => [
        {
          type: "custom",
          customType: "assignment-binding",
          data: {
            project: "atlas",
            assignment_id: "1234abcd",
            claimed_at: row.assignment.claimed_at,
            difficulty: row.assignment.difficulty,
            earlier_notes: "earlier text",
          },
        },
      ],
      getSessionId: () => "11111111-1111-4111-8111-111111111111",
      getSessionFile: () => "/private/session.jsonl",
    },
  } as unknown as ExtensionContext;
  await handlers.get("session_start")!({ reason: "new" }, ctx);
  await next!("", ctx);
  expect(tools.has("register_worker_abilities")).toBe(false);
  expect(sendMessage).toHaveBeenCalledWith(
    {
      customType: "assignment-todo",
      content: JSON.stringify({
        assignment: row.assignment,
        todos: row.todos,
        current_todo: { ...row.todos[0], status: "in_progress" },
        workspace: { directory: "/private/assignment", notePath: "/private/assignment/note.md" },
        earlier_notes: "earlier text",
      }),
      display: true,
    },
    { triggerTurn: true, deliverAs: "followUp" },
  );
  expect(setActiveTools).toHaveBeenCalled();
  expect(setActiveTools.mock.calls[0][0]).toContain("report_execution_result");
  for (const tool of ["delegate", "delegate_modes", "send_agent_message", "reply_agent_message"]) {
    expect(setActiveTools.mock.calls[0][0]).toContain(tool);
  }
  expect(setActiveTools.mock.calls[0][0]).not.toContain("mcp__assignments__claim_assignment");
  await handlers.get("session_shutdown")!({}, ctx);
});

test.each([undefined, "", "general", "Coder", "private-credential-sentinel"])(
  "invalid configured worker type %j refuses before networking or a model turn",
  async (value) => {
    vi.useFakeTimers();
    vi.stubEnv("BATTUTA_WORKER_TYPE", value);
    const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => Promise<void>>();
    const sendMessage = vi.fn();
    await worker({
      on: (name: string, fn: unknown) => handlers.set(name, fn as never),
      registerTool: vi.fn(),
      registerCommand: vi.fn(),
      sendMessage,
      sendUserMessage: vi.fn(),
      setActiveTools: vi.fn(),
    } as unknown as ExtensionAPI);
    const ctx = {
      isIdle: () => true,
      hasPendingMessages: () => false,
      sessionManager: { getEntries: () => [], getSessionId: () => crypto.randomUUID() },
    } as unknown as ExtensionContext;
    vi.stubEnv("SUPABASE_URL", "http://127.0.0.1:54321");
    vi.stubEnv("SUPABASE_SECRET_KEY", "local-test-key");
    try {
      await expect(handlers.get("session_start")!({ reason: "startup" }, ctx)).rejects.toThrow();
      if (value === "private-credential-sentinel")
        await expect(
          handlers.get("session_start")!({ reason: "startup" }, ctx),
        ).rejects.not.toThrow("private-cr");
      expect(backend.subscribe).not.toHaveBeenCalled();
      expect(backend.list).not.toHaveBeenCalled();
      expect(sendMessage).not.toHaveBeenCalled();
    } finally {
      await handlers.get("session_shutdown")!({}, ctx);
      vi.unstubAllEnvs();
    }
  },
);

async function bootWorker(sendUserMessage = vi.fn()) {
  backend.list.mockResolvedValue({ ok: true, assignments: [] });
  const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => Promise<void>>();
  const tools = new Map<string, { execute: (id: string, args: unknown) => Promise<unknown> }>();
  const setActiveTools = vi.fn();
  let next: (_args: string, ctx: ExtensionContext) => Promise<void> = () => Promise.resolve();
  await worker({
    on: (name: string, fn: unknown) => handlers.set(name, fn as never),
    registerTool: (tool: { name: string; execute: never }) => tools.set(tool.name, tool),
    sendMessage: vi.fn(),
    appendEntry: vi.fn(),
    registerCommand: (_name: string, options: { handler: typeof next }) => {
      next = options.handler;
    },
    sendUserMessage,
    setActiveTools,
  } as unknown as ExtensionAPI);
  const ctx = {
    isIdle: () => true,
    hasPendingMessages: () => false,
    cwd: "/private/worker",
    newSession: vi.fn(() => Promise.resolve({ cancelled: false })),
    sessionManager: { getEntries: () => [], getSessionId: () => crypto.randomUUID() },
  } as unknown as ExtensionContext;
  vi.stubEnv("SUPABASE_URL", "http://127.0.0.1:54321");
  vi.stubEnv("SUPABASE_SECRET_KEY", "local-test-key");
  await handlers.get("session_start")!({ reason: "startup" }, ctx);
  return { handlers, tools, setActiveTools, next: () => next("", ctx), ctx };
}

test.each([
  ["active", true],
  ["done", true],
  ["in_process", false],
  ["blocked", false],
  ["cancelled", false],
])("an idle worker given a %s assignment change wakes: %s", async (status, wakes) => {
  const sendUserMessage = vi.fn();
  const { handlers, ctx } = await bootWorker(sendUserMessage);
  sendUserMessage.mockClear();
  const change = backend.on.mock.calls[0][2] as (event: unknown) => void;
  change({ new: { id: "ffffffff", status } });
  expect(sendUserMessage).toHaveBeenCalledTimes(wakes ? 1 : 0);
  await handlers.get("session_shutdown")!({}, ctx);
});

test("worker-next does nothing while a delegate run is active", async () => {
  const { next, handlers, ctx } = await bootWorker();
  delegate.active = true;
  await next();
  expect(backend.list).not.toHaveBeenCalled();
  delegate.active = false;
  await next();
  expect(backend.list).toHaveBeenCalledTimes(1);
  await handlers.get("session_shutdown")!({}, ctx);
});

test("report_execution_result refuses while a delegate run is active", async () => {
  const { tools, handlers, ctx } = await bootWorker();
  delegate.active = true;
  await expect(
    tools
      .get("report_execution_result")!
      .execute("id", { outcome: "completed", summary: "x", evidence: [] }),
  ).rejects.toThrow("a delegated run is still active; wait for its finished message or stop it");
  delegate.active = false;
  await handlers.get("session_shutdown")!({}, ctx);
});

test("the delegate control tools are in the active tool list", async () => {
  const { setActiveTools, handlers, ctx } = await bootWorker();
  expect(setActiveTools.mock.calls[0][0]).toEqual(
    expect.arrayContaining(["delegate", "delegate_reply", "delegate_status", "delegate_stop"]),
  );
  await handlers.get("session_shutdown")!({}, ctx);
});

/** A worker restored onto an in_process assignment whose first TODO has been dispatched. */
async function bootBound() {
  vi.useFakeTimers();
  const row = detail();
  row.assignment.status = "in_process";
  row.assignment.claimed_at = "2026-11-05T12:00:00Z";
  row.assignment.claimed_by = "worker-1";
  backend.get.mockResolvedValue(row);
  backend.start.mockResolvedValue({
    ok: true,
    assignment: row.assignment,
    todo: { ...row.todos[0], status: "in_progress" },
  });
  backend.block.mockImplementation((input: { blocker: string }) => {
    row.assignment.status = "blocked";
    row.assignment.blocker = input.blocker;
    return Promise.resolve({ ok: true, assignment: row.assignment });
  });
  const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => Promise<void>>();
  const sendMessage = vi.fn();
  const tools = new Map<
    string,
    { execute: (id: string, args: unknown, ...rest: unknown[]) => Promise<unknown> }
  >();
  let next: (_args: string, ctx: ExtensionContext) => Promise<void> = () => Promise.resolve();
  await worker({
    on: (name: string, fn: unknown) => handlers.set(name, fn as never),
    registerTool: (tool: { name: string; execute: never }) => tools.set(tool.name, tool),
    registerCommand: (_name: string, options: { handler: typeof next }) => {
      next = options.handler;
    },
    appendEntry: vi.fn(),
    sendMessage,
    sendUserMessage: vi.fn(),
    setActiveTools: vi.fn(),
  } as unknown as ExtensionAPI);
  const ctx = {
    isIdle: () => true,
    hasPendingMessages: () => false,
    abort: vi.fn(),
    sessionManager: {
      getEntries: () => [
        {
          type: "custom",
          customType: "assignment-binding",
          data: {
            project: "atlas",
            assignment_id: "1234abcd",
            claimed_at: row.assignment.claimed_at,
            claimed_by: "worker-1",
            difficulty: row.assignment.difficulty,
          },
        },
      ],
      getSessionId: () => "11111111-1111-4111-8111-111111111111",
      getSessionFile: () => "/private/session.jsonl",
    },
  } as unknown as ExtensionContext;
  vi.stubEnv("SUPABASE_URL", "http://127.0.0.1:54321");
  vi.stubEnv("SUPABASE_SECRET_KEY", "local-test-key");
  await handlers.get("session_start")!({ reason: "new" }, ctx);
  await next("", ctx);
  const shutdown = () => handlers.get("session_shutdown")!({}, ctx);
  return { handlers, tools, sendMessage, ctx, row, shutdown };
}

test("a cancel of the bound assignment from the stream stops the agent and reports it", async () => {
  const { ctx, row, shutdown } = await bootBound();
  row.assignment.status = "cancelled";
  const change = backend.on.mock.calls[0][2] as (event: unknown) => void;
  change({
    new: { id: row.assignment.id, status: "cancelled", claimed_at: row.assignment.claimed_at },
  });
  const { abort } = ctx as unknown as { abort: ReturnType<typeof vi.fn> };
  await vi.waitFor(() => expect(abort).toHaveBeenCalled());
  await vi.waitFor(() => expect(backend.mail).toHaveBeenCalledTimes(1));
  await shutdown();
});

test("ask_manager sends a question with requirements to the configured manager", async () => {
  const { tools, ctx, shutdown } = await bootBound();
  await tools
    .get("ask_manager")!
    .execute(
      "id",
      { objective: "Which API?", requirements: ["Name the API"] },
      undefined,
      undefined,
      ctx,
    );
  expect(backend.mail).toHaveBeenCalledWith(expect.anything(), {
    senderRole: "worker-1",
    recipientRole: "manager",
    conversationId: "11111111-1111-4111-8111-111111111111",
    content: { project: "atlas", objective: "Which API?", requirements: ["Name the API"] },
    messageType: "chat",
    replyExpectation: { window: "long" },
  });
  await shutdown();
});

test("any Manager mail ends the wait, so no chase follows", async () => {
  const { tools, handlers, ctx, shutdown } = await bootBound();
  await tools
    .get("ask_manager")!
    .execute(
      "id",
      { objective: "Which API?", requirements: ["Name the API"] },
      undefined,
      undefined,
      ctx,
    );
  await handlers.get("message_start")!(
    {
      message: {
        role: "custom",
        customType: "agent-mail",
        content: JSON.stringify({ sender: "manager", recipient: "worker-1" }),
      },
    },
    ctx,
  );
  await vi.advanceTimersByTimeAsync(settings().ask.chase_after * 1000 * 2);
  expect(backend.mail).toHaveBeenCalledTimes(1);
  await shutdown();
});

test("Manager mail to a held worker is followed by one idle reminder once the turn settles", async () => {
  const { tools, handlers, sendMessage, row, ctx, shutdown } = await bootBound();
  const held = {
    ...row.todos[0],
    status: "in_progress",
    outcome: "Draft ready",
    held_for: "Waiting for the Manager's approval",
  };
  backend.record.mockResolvedValueOnce({ ok: true, assignment: row.assignment, todo: held });
  await tools.get("report_execution_result")!.execute("id", {
    outcome: "held",
    summary: "Draft ready",
    evidence: [],
    blocker: "Waiting for the Manager's approval",
  });
  await handlers.get("message_start")!(
    {
      message: {
        role: "custom",
        customType: "agent-mail",
        content: JSON.stringify({ sender: "manager", recipient: "worker-1" }),
      },
    },
    ctx,
  );
  await handlers.get("agent_settled")!({ aborted: false }, ctx);
  expect(sendMessage).toHaveBeenLastCalledWith(
    expect.objectContaining({ customType: "assignment-reminder" }),
    { triggerTurn: true, deliverAs: "followUp" },
  );
  expect(backend.block).not.toHaveBeenCalled();
  await shutdown();
});

test("an errored agent run blocks the TODO with the described error once it settles", async () => {
  const { handlers, ctx, shutdown } = await bootBound();
  await handlers.get("agent_end")!(
    { messages: [{ role: "assistant", stopReason: "error", errorMessage: "insufficient_quota" }] },
    ctx,
  );
  await handlers.get("agent_settled")!({ aborted: false }, ctx);
  expect(backend.block).toHaveBeenCalledTimes(1);
  await shutdown();
});

test("a retried run that recovers does not block", async () => {
  const { handlers, ctx, sendMessage, shutdown } = await bootBound();
  await handlers.get("agent_end")!(
    { messages: [{ role: "assistant", stopReason: "error", errorMessage: "overloaded" }] },
    ctx,
  );
  await handlers.get("agent_end")!({ messages: [{ role: "assistant", stopReason: "stop" }] }, ctx);
  await handlers.get("agent_settled")!({ aborted: false }, ctx);
  expect(backend.block).not.toHaveBeenCalled();
  expect(sendMessage).toHaveBeenLastCalledWith(
    expect.objectContaining({ customType: "assignment-reminder" }),
    { triggerTurn: true, deliverAs: "followUp" },
  );
  await shutdown();
});

// With no bound TODO there is no assignment record to block, so mail is the only way upstream.
// Pi turns a thrown run into the same failed assistant message as a provider error.
test.each([
  ["the turn ends with stopReason error", [], "429 insufficient_quota"],
  ["the runner throws", [{ type: "text", text: "" }], "No API key found for provider"],
])(
  "a failed run with no bound assignment is escalated to the Manager: %s",
  async (_case, content, errorMessage) => {
    const { handlers, ctx } = await bootWorker();
    const message = { role: "assistant", content, stopReason: "error", errorMessage };
    await handlers.get("agent_end")!({ messages: [message] }, ctx);
    await handlers.get("agent_settled")!({ aborted: false }, ctx);
    await vi.waitFor(() =>
      expect(backend.mail).toHaveBeenCalledWith(
        expect.anything(),
        expect.objectContaining({ senderRole: "worker-1", recipientRole: "manager" }),
      ),
    );
    await handlers.get("session_shutdown")!({}, ctx);
  },
);

/** One failed run as Pi reports it: each attempt ends a loop, and the run settles once after retries. */
async function failRun(
  { handlers, ctx }: Pick<Awaited<ReturnType<typeof bootWorker>>, "handlers" | "ctx">,
  attempts: { stopReason: string; errorMessage?: string }[],
  aborted = false,
) {
  for (const attempt of attempts)
    await handlers.get("agent_end")!({ messages: [{ role: "assistant", ...attempt }] }, ctx);
  await handlers.get("agent_settled")!({ aborted }, ctx);
}
const failedWith = (errorMessage: string) => ({ stopReason: "error", errorMessage });

test.each([
  ["a final error after retries", [failedWith("a"), failedWith("b")], false, 1],
  ["an error that a retry recovered", [failedWith("a"), { stopReason: "stop" }], false, 0],
  ["a deliberate abort", [failedWith("a")], true, 0],
])("with no bound assignment, %s", async (_case, attempts, aborted, sent) => {
  const booted = await bootWorker();
  await failRun(booted, attempts, aborted);
  expect(backend.mail).toHaveBeenCalledTimes(sent);
  await booted.handlers.get("session_shutdown")!({}, booted.ctx);
});

test("repeated failures with no bound assignment are deduplicated and capped per window", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  const booted = await bootWorker();
  await failRun(booted, [failedWith("offline")]);
  await failRun(booted, [failedWith("offline")]);
  expect(backend.mail).toHaveBeenCalledTimes(1);
  for (const error of ["a", "b", "c", "d"]) await failRun(booted, [failedWith(error)]);
  expect(backend.mail).toHaveBeenCalledTimes(3);
  vi.advanceTimersByTime(600_000);
  await failRun(booted, [failedWith("offline")]);
  expect(backend.mail).toHaveBeenCalledTimes(4);
  await booted.handlers.get("session_shutdown")!({}, booted.ctx);
});

test("the escalation names the source mail and its project", async () => {
  const booted = await bootWorker();
  const content = JSON.stringify({
    message_ref: { conversation_id: "c-1", id: "bbbbbbbbbbbb" },
    content: { project: "atlas" },
  });
  await booted.handlers.get("message_start")!(
    { message: { role: "custom", customType: "agent-mail", content } },
    booted.ctx,
  );
  await failRun(booted, [failedWith("offline")]);
  const sent = backend.mail.mock.calls[0][1] as { content: { project: string; body: string } };
  expect(sent.content.project).toBe("atlas");
  expect(sent.content.body).toContain("c-1:bbbbbbbbbbbb");
  await booted.handlers.get("session_shutdown")!({}, booted.ctx);
});

test("a failure on a bound assignment is reported once, by its blocked report", async () => {
  const booted = await bootBound();
  await failRun(booted, [failedWith("offline")]);
  expect(backend.block).toHaveBeenCalledTimes(1);
  expect(backend.mail).toHaveBeenCalledTimes(1);
  await booted.shutdown();
});

test("the heartbeat renews while bound and stops at shutdown", async () => {
  const { shutdown } = await bootBound();
  await vi.advanceTimersByTimeAsync(settings().heartbeat.interval * 1000);
  expect(backend.renew).toHaveBeenCalledTimes(1);
  await shutdown();
  await vi.advanceTimersByTimeAsync(settings().heartbeat.interval * 1000 * 3);
  expect(backend.renew).toHaveBeenCalledTimes(1);
});

test("session shutdown removes the worker's signal handlers, so replaced sessions do not accumulate", async () => {
  const before = process.listenerCount("SIGTERM") + process.listenerCount("SIGINT");
  const { shutdown } = await bootBound();
  await shutdown();
  expect(process.listenerCount("SIGTERM") + process.listenerCount("SIGINT")).toBe(before);
});

test("a long sleep is refused only while a delegate run is active", async () => {
  const { handlers, ctx } = await bootWorker();
  const toolCall = (command: string) =>
    handlers.get("tool_call")!({ toolName: "bash", input: { command } }, ctx);
  delegate.active = true;
  expect(await toolCall("sleep 600")).toMatchObject({ block: true });
  expect(await toolCall("sleep 60")).toBeUndefined();
  delegate.active = false;
  expect(await toolCall("sleep 600")).toBeUndefined();
  await handlers.get("session_shutdown")!({}, ctx);
});

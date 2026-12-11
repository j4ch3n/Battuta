// A failed Manager turn must reach CoS from the runner boundary: the failed model turn cannot send it.
import { randomUUID } from "node:crypto";
import { afterEach, expect, test, vi } from "vitest";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import extension from "../index.ts";

const invoke = vi.hoisted(() =>
  // The agent-mail function stores the request and returns the stored row.
  vi.fn((_name: string, { body }: { body: Record<string, unknown> }) =>
    Promise.resolve({
      data: {
        data: {
          conversation_id: body.conversation_id,
          id: "aaaaaaaaaaaa",
          sender: body.sender_role,
          recipient: body.recipient_role,
          message_type: body.message_type,
          content: body.content,
          delivery: "queue",
          status: "created",
          in_reply_to: null,
          response_due: null,
          created_at: "2026-01-01T00:00:00Z",
          read_at: null,
          replied_at: null,
        },
      },
      error: null,
    }),
  ),
);
const inbox = vi.hoisted(() => [] as object[]);
vi.mock("@supabase/supabase-js", async (importOriginal) => {
  // A mailbox, empty unless a test fills it.
  const query = {
    select: () => query,
    eq: () => query,
    or: () => query,
    order: () => query,
    range: () => Promise.resolve({ data: inbox, error: null }),
  };
  const channel = { on: () => channel, subscribe: () => channel };
  return {
    ...(await importOriginal<typeof import("@supabase/supabase-js")>()),
    createClient: () => ({
      functions: { invoke },
      from: () => query,
      channel: () => channel,
      removeChannel: () => Promise.resolve("ok"),
    }),
  };
});

afterEach(() => {
  inbox.length = 0;
  vi.useRealTimers();
  vi.clearAllMocks();
  vi.unstubAllEnvs();
});

async function boot() {
  vi.stubEnv("AGENT_ID", "manager");
  vi.stubEnv("SUPABASE_URL", "http://127.0.0.1:54321");
  vi.stubEnv("SUPABASE_SECRET_KEY", "local-test-key");
  const handlers = new Map<string, (event: unknown, ctx: ExtensionContext) => unknown>();
  extension({
    on: (name: string, handler: never) => handlers.set(name, handler),
    registerTool: vi.fn(),
    appendEntry: vi.fn(),
    sendMessage: vi.fn(),
  } as unknown as ExtensionAPI);
  const sessionId = randomUUID();
  const ctx = {
    sessionManager: { getSessionId: () => sessionId, getBranch: () => [] },
    ui: { notify: vi.fn() },
  } as unknown as ExtensionContext;
  const emit = async (name: string, event: object) => {
    await handlers.get(name)?.(event, ctx);
  };
  await emit("session_start", {});
  return emit;
}

// Pi turns a thrown run into the same failed assistant message as a provider error.
test.each([
  ["the turn ends with stopReason error", [], "429 insufficient_quota"],
  ["the runner throws", [{ type: "text", text: "" }], "No API key found for provider"],
])("a Manager run that fails is escalated to CoS: %s", async (_case, content, errorMessage) => {
  const emit = await boot();
  const message = { role: "assistant", content, stopReason: "error", errorMessage };

  // The events Pi emits for a failed run, in order.
  await emit("turn_end", { message, toolResults: [], outcome: "error" });
  await emit("agent_end", { messages: [message] });
  await emit("agent_before_settle", { outcome: "error" });
  await emit("agent_settled", { aborted: false });

  await vi.waitFor(() =>
    expect(invoke).toHaveBeenCalledWith(
      "agent-mail",
      expect.objectContaining({
        body: expect.objectContaining({
          operation: "send",
          sender_role: "manager",
          recipient_role: "cos",
        }) as unknown,
      }),
    ),
  );
  await emit("session_shutdown", {});
});

/** One failed run as Pi reports it: each attempt ends a loop, and the run settles once after retries. */
async function failRun(
  emit: Awaited<ReturnType<typeof boot>>,
  attempts: { stopReason: string; errorMessage?: string }[],
  aborted = false,
) {
  for (const attempt of attempts)
    await emit("agent_end", { messages: [{ role: "assistant", ...attempt }] });
  await emit("agent_settled", { aborted });
}
const failedWith = (errorMessage: string) => ({ stopReason: "error", errorMessage });
const escalations = () => invoke.mock.calls.filter(([, { body }]) => body.operation === "send");

test.each([
  ["a final error after retries", [failedWith("a"), failedWith("b")], false, 1],
  ["an error that a retry recovered", [failedWith("a"), { stopReason: "stop" }], false, 0],
  ["a deliberate abort", [failedWith("a")], true, 0],
])("at agent_settled, %s", async (_case, attempts, aborted, sent) => {
  const emit = await boot();
  await failRun(emit, attempts, aborted);
  expect(escalations()).toHaveLength(sent);
  await emit("session_shutdown", {});
});

test("repeated failures are deduplicated and capped per window", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  const emit = await boot();
  await failRun(emit, [failedWith("offline")]);
  await failRun(emit, [failedWith("offline")]);
  expect(escalations()).toHaveLength(1);
  for (const error of ["a", "b", "c", "d"]) await failRun(emit, [failedWith(error)]);
  expect(escalations()).toHaveLength(3);
  vi.advanceTimersByTime(600_000);
  await failRun(emit, [failedWith("offline")]);
  expect(escalations()).toHaveLength(4);
  await emit("session_shutdown", {});
});

test("the escalation names the model, the error and the source message", async () => {
  const ref = { conversation_id: randomUUID(), id: "bbbbbbbbbbbb" };
  inbox.push({
    ...ref,
    sender: "cos",
    recipient: "manager",
    message_type: "chat",
    content: { project: "atlas", objective: "Plan it" },
    delivery: "queue",
    status: "created",
    in_reply_to: null,
    response_due: null,
    created_at: "2026-01-01T00:00:00Z",
    read_at: null,
    replied_at: null,
  });
  const emit = await boot();
  await emit("message_start", {
    message: { role: "custom", customType: "agent-mail", details: { message_ref: ref } },
  });
  await failRun(emit, [{ ...failedWith("offline"), provider: "acme", model: "acme-1" } as never]);
  const content = escalations()[0][1].body.content as { project: string; body: string };
  expect(content.project).toBe("atlas");
  for (const part of ["acme", "acme-1", "offline", `${ref.conversation_id}:${ref.id}`])
    expect(content.body).toContain(part);
  await emit("session_shutdown", {});
});

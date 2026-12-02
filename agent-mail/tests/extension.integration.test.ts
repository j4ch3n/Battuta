import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { test } from "vitest";
import extension from "../index.ts";
import { cleanup, db, ok, row, secret, url, wait } from "./local.ts";
import type {
  BoundaryResult,
  ExtensionAPI,
  ExtensionContext,
} from "@earendil-works/pi-coding-agent";
import type { Static } from "typebox";
import {
  reference,
  SendArguments,
  validate,
  type Message,
  type MessageContent,
  type MessageReference,
} from "../schemas.ts";
import { content, requestContent, completedContent } from "./fixtures.ts";

type Delivery = {
  customType: string;
  content: string;
  display: boolean;
  details: { message_ref: MessageReference; owner_update?: string };
  options?: { deliverAs?: string };
};
type Entry =
  | {
      type: "custom_message";
      customType: string;
      content?: string;
      details: { message_ref: MessageReference };
    }
  | { type: "custom"; customType: string; data: unknown }
  | { type: "message"; message: { role: string; content: { type: "text"; text: string }[] } };
type Handler = (event?: unknown, context?: ExtensionContext) => Promise<unknown>;
type Tool = {
  name: string;
  execute: (
    callId: string,
    args: unknown,
    signal: undefined,
    update: undefined,
    context: ExtensionContext,
  ) => Promise<{ details: { message_ref: MessageReference } }>;
};

function session(
  role: string,
  id: string = randomUUID(),
  entries: Entry[] = [],
  autoAccept = true,
) {
  process.env.AGENT_ID = role;
  const handlers = new Map<string, Handler>(),
    tools = new Map<string, Tool>(),
    messages: Delivery[] = [];
  const notices: string[] = [];
  const ctx = {
    sessionManager: { getSessionId: () => id, getBranch: () => entries },
    ui: {
      notify(message: string) {
        notices.push(message);
      },
    },
  } as unknown as ExtensionContext;
  const accept = async (message: Delivery) => {
    entries.push({
      type: "custom_message",
      customType: message.customType,
      content: message.content,
      details: message.details,
    });
    await handlers.get("message_start")?.({ message: { role: "custom", ...message } });
  };
  const pi = {
    on(name: string, handler: Handler) {
      handlers.set(name, handler);
    },
    registerTool(tool: Tool) {
      tools.set(tool.name, tool);
    },
    appendEntry(customType: string, data: unknown) {
      entries.push({ type: "custom", customType, data });
    },
    sendMessage(message: Delivery, options?: Delivery["options"]) {
      message.options = options;
      messages.push(message);
      if (autoAccept) void accept(message);
    },
  };
  extension(pi as unknown as ExtensionAPI);
  return {
    id,
    pi,
    tools,
    ctx,
    messages,
    entries,
    accept,
    notices,
    settle: (outcome = "completed") =>
      handlers.get("agent_before_settle")!({ outcome }, ctx) as Promise<BoundaryResult | void>,
    execute: (name: string, args: unknown) =>
      tools.get(name)!.execute(randomUUID(), args, undefined, undefined, ctx),
    start: () => handlers.get("session_start")!({}, ctx),
    stop: () => handlers.get("session_shutdown")!(),
  };
}
const intent = (
  summary: string,
  recipient: string = "manager",
  expectation: Static<typeof SendArguments>["reply_expectation"] = null,
): Static<typeof SendArguments> => ({
  recipient,
  message_type: "chat",
  content: expectation ? requestContent(summary) : content(summary),
  reply_expectation: expectation,
});

// Assignment tables are not directly writable by the service role, so rows stay in the throwaway test stack.
async function claimedAssignment(claimedBy: string) {
  const project = `mail-routing-${randomUUID()}`;
  const created = ok(
    await db.rpc("assignment_create", {
      p_project: project,
      p_goal: "Routing check",
      p_initial_todos: ["Work"],
      p_worker_type: "coder",
    }),
  ) as { assignment: { id: string } };
  const id = created.assignment.id;
  ok(
    await db.rpc("assignment_claim", {
      p_project: project,
      p_assignment_id: id,
      p_claimed_by: claimedBy,
      p_worker_type: "coder",
      p_conversation_id: randomUUID(),
    }),
  );
  return id;
}

test("final tool validation rejects oversized post-hook briefs before transport and retains bounded memory references", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const cos = session("cos");
  try {
    await cos.start();
    const args = intent("Compare low-maintenance calendar options", "manager", {
      window: "medium",
    });
    validate(SendArguments, args);
    args.content.body = "x".repeat(4001);
    await assert.rejects(cos.execute("send_agent_message", args));
    assert.deepEqual(
      ok(await db.from("agent_messages").select("id").eq("conversation_id", cos.id)),
      [],
    );
    args.content.body = `memory-context:ready; owner-confirmed low-maintenance constraint; memory:${"a".repeat(64)}`;
    const sent = await cos.execute("send_agent_message", args);
    assert.equal((await row(sent.details.message_ref)).content.body, args.content.body);
  } finally {
    await cos.stop();
    await cleanup([cos.id]);
  }
});

test("different Pi UUIDs communicate by role; JSON delivery, acceptance, replies and session changes", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const cos = session("cos"),
    lead = session("manager", randomUUID(), [], false),
    sessions = [cos, lead];
  const conversations = [cos.id];
  try {
    assert.notEqual(cos.id, lead.id);
    await cos.start();
    await lead.start();
    const sent = await cos.execute(
      "send_agent_message",
      intent("Technical question", "manager", { window: "medium" }),
    );
    const ref = sent.details.message_ref;
    await wait(() => lead.messages.some((message) => message.details.message_ref.id === ref.id));
    const delivered = lead.messages.find((message) => message.details.message_ref.id === ref.id);
    assert.ok(delivered);
    const envelope = JSON.parse(delivered.content) as {
      message_ref: MessageReference;
      in_reply_to: MessageReference | null;
      sender: string;
    };
    assert.deepEqual(envelope.message_ref, ref);
    assert.equal(envelope.in_reply_to, null);
    assert.equal(envelope.sender, "cos");
    assert.equal((await row(ref)).status, "created"); // Receipt alone is not read.
    await lead.accept(delivered);
    await wait(async () => (await row(ref)).status === "read");
    const answer = await lead.execute("reply_agent_message", {
      parent: ref,
      message_type: "chat",
      content: content("Technical answer"),
      reply_expectation: null,
    });
    assert.equal(answer.details.message_ref.conversation_id, cos.id);
    await wait(() =>
      cos.messages.some(
        (message) => message.details.message_ref.id === answer.details.message_ref.id,
      ),
    );
    assert.deepEqual(
      (JSON.parse(cos.messages.at(-1)!.content) as { in_reply_to: MessageReference }).in_reply_to,
      ref,
    );
    assert.equal((await row(ref)).status, "replied");
    await assert.rejects(() =>
      lead.execute("reply_agent_message", {
        parent: ref,
        message_type: "chat",
        content: content("Duplicate"),
        reply_expectation: null,
      }),
    );
    await cos.stop();
    const resumed = session("cos", cos.id, cos.entries);
    sessions.push(resumed);
    await resumed.start();
    assert.equal(resumed.messages.length, 0);
    // Change the active session: new root sends use its UUID, never a cached ID.
    const nextId = randomUUID();
    conversations.push(nextId);
    resumed.ctx.sessionManager.getSessionId = () => nextId;
    await resumed.start();
    const next = await resumed.execute("send_agent_message", intent("New session"));
    assert.equal(next.details.message_ref.conversation_id, nextId);
    assert.equal((await row(next.details.message_ref)).recipient, "manager");
  } finally {
    for (const item of sessions.reverse()) await item.stop();
    await cleanup(conversations);
  }
});

test("append-before-ack recovery and failed acknowledgement retry do not reinject mail", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const conversation = randomUUID();
  const stored = ok(
    await db
      .rpc("agent_mail_send", {
        p_sender_role: "cos",
        p_recipient_role: "manager",
        p_conversation_id: conversation,
        p_message_type: "chat",
        p_content: content("Recover me"),
        p_response_due_minutes: null,
      })
      .single<Message>(),
  );
  const ref = { conversation_id: conversation, id: stored.id };
  const originalFetch = globalThis.fetch;
  let failRead = true;
  globalThis.fetch = async (input, init) => {
    if (
      (input instanceof Request ? input.url : input.toString()).includes(
        "/functions/v1/agent-mail",
      ) &&
      typeof init?.body === "string" &&
      (JSON.parse(init.body) as { operation: string }).operation === "read" &&
      failRead
    ) {
      failRead = false;
      return Response.json({ error: "Temporary acknowledgement failure" }, { status: 500 });
    }
    return originalFetch(input, init);
  };
  const lead = session("manager", randomUUID(), [
    { type: "custom_message", customType: "agent-mail", details: { message_ref: ref } },
  ]);
  try {
    await lead.start();
    assert.equal(failRead, false);
    assert.equal((await row(ref)).status, "created");
    assert.equal(lead.messages.length, 0);
    await wait(async () => (await row(ref)).status === "read");
    assert.equal(lead.messages.length, 0);
  } finally {
    globalThis.fetch = originalFetch;
    await lead.stop();
    await cleanup([conversation]);
  }
});

test("complete reports cover original requirements, including after an initial progress reply", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const conversation = randomUUID(),
    lead = session("manager");
  const requirements = ["Retain the original task", "Do not create duplicate retry work"];
  const parent = ok(
    await db
      .rpc("agent_mail_send", {
        p_sender_role: "cos",
        p_recipient_role: "manager",
        p_conversation_id: conversation,
        p_message_type: "chat",
        p_content: requestContent("Implement retry behavior", requirements),
        p_response_due_minutes: 10,
      })
      .single<Message>(),
  );
  const ref = { conversation_id: conversation, id: parent.id };
  try {
    await lead.start();
    await wait(async () => (await row(ref)).status === "read");
    await assert.rejects(
      () =>
        lead.execute("reply_agent_message", {
          parent: ref,
          message_type: "chat",
          content: completedContent("Done", [requirements[0]]),
          reply_expectation: null,
        }),
      /Do not create duplicate retry work/,
    );
    assert.equal((await row(ref)).status, "read");
    const progress = await lead.execute("reply_agent_message", {
      parent: ref,
      message_type: "chat",
      content: content("Implementation started", {
        result: { state: "in_progress", checks: [] },
      }),
      reply_expectation: null,
    });
    assert.equal(await lead.settle(), undefined); // Responding is not a completion claim.
    const followup = {
      recipient: "cos",
      message_type: "chat",
      reply_expectation: null,
      content: completedContent("Verified retry behavior", requirements),
    };
    // Linking the initial progress reply still resolves its original request.
    followup.content.related_messages = [progress.details.message_ref];
    const incomplete = {
      ...followup,
      content: { ...followup.content, result: completedContent("Done", [requirements[0]]).result },
    };
    await assert.rejects(
      () => lead.execute("send_agent_message", incomplete),
      /Do not create duplicate retry work/,
    );
    const report = await lead.execute("send_agent_message", followup);
    assert.equal((await row(report.details.message_ref)).content.result?.state, "complete");
  } finally {
    await lead.stop();
    await cleanup([lead.id, conversation]);
  }
});

test("required-reply guard corrects missing mail twice, reports failure, and recovers read requests", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const conversation = randomUUID(),
    lead = session("manager"),
    sessions = [lead];
  const parent = ok(
    await db
      .rpc("agent_mail_send", {
        p_sender_role: "cos",
        p_recipient_role: "manager",
        p_conversation_id: conversation,
        p_message_type: "chat",
        p_content: requestContent("Please investigate"),
        p_response_due_minutes: 10,
      })
      .single<Message>(),
  );
  const ref = { conversation_id: conversation, id: parent.id };
  try {
    await lead.start();
    await wait(async () => (await row(ref)).status === "read");
    assert.equal(await lead.settle("aborted"), undefined);
    for (let attempt = 0; attempt < 2; attempt++) {
      const boundary = await lead.settle();
      assert.equal(boundary?.continue, true);
      const entry = boundary?.entries?.[0];
      assert.ok(entry?.type === "custom_message" && typeof entry.content === "string");
      assert.match(entry.content, /reply_agent_message/);
    }
    assert.equal(await lead.settle(), undefined);
    assert.ok(lead.notices.some((notice) => notice.includes("two correction turns")));
    assert.equal((await row(ref)).status, "read");
    await lead.stop();
    // A new Pi session receives only unanswered read requests, not all old mail.
    const recovered = session("manager");
    sessions.push(recovered);
    await recovered.start();
    assert.equal(recovered.messages.length, 1);
    assert.equal((await recovered.settle())?.continue, true);
    await recovered.execute("reply_agent_message", {
      parent: ref,
      message_type: "chat",
      content: content("Here are the findings"),
      reply_expectation: null,
    });
    assert.equal(await recovered.settle(), undefined);
    assert.equal((await row(ref)).status, "replied");
  } finally {
    for (const item of sessions.reverse()) await item.stop();
    await cleanup([conversation]);
  }
});

test("ambiguous reply failures persist across restart and never trigger automatic write replay", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const conversation = randomUUID(),
    lead = session("manager"),
    sessions = [lead];
  const parent = ok(
    await db
      .rpc("agent_mail_send", {
        p_sender_role: "cos",
        p_recipient_role: "manager",
        p_conversation_id: conversation,
        p_message_type: "chat",
        p_content: requestContent("Investigate"),
        p_response_due_minutes: 10,
      })
      .single<Message>(),
  );
  const ref = { conversation_id: conversation, id: parent.id };
  const originalFetch = globalThis.fetch;
  const answer = {
    parent: ref,
    message_type: "chat",
    content: content("Findings"),
    reply_expectation: null,
  };
  let writes = 0;
  try {
    await lead.start();
    await wait(async () => (await row(ref)).status === "read");
    globalThis.fetch = async (input, init) => {
      if (
        (input instanceof Request ? input.url : input.toString()).includes(
          "/functions/v1/agent-mail",
        ) &&
        typeof init?.body === "string" &&
        (JSON.parse(init.body) as { operation: string }).operation === "reply"
      ) {
        writes++;
        return Response.json({ error: "Connection lost; delivery unknown" }, { status: 500 });
      }
      return originalFetch(input, init);
    };
    await assert.rejects(() => lead.execute("reply_agent_message", answer), /delivery unknown/);
    assert.equal(await lead.settle(), undefined);
    await lead.stop();
    const recovered = session("manager", lead.id, lead.entries);
    sessions.push(recovered);
    await recovered.start();
    assert.equal(await recovered.settle(), undefined);
    await assert.rejects(
      () => recovered.execute("reply_agent_message", answer),
      /delivery is uncertain/,
    );
    assert.equal(writes, 1);
    // Reconciliation recognizes a reply which eventually committed elsewhere.
    globalThis.fetch = originalFetch;
    ok<unknown>(
      await db.rpc("agent_mail_reply", {
        p_sender_role: "manager",
        p_parent_conversation_id: conversation,
        p_parent_id: ref.id,
        p_message_type: "chat",
        p_content: content("Findings"),
        p_response_due_minutes: null,
      }),
    );
    assert.equal(await recovered.settle(), undefined);
    assert.equal((await row(ref)).status, "replied");
  } finally {
    globalThis.fetch = originalFetch;
    for (const item of sessions.reverse()) await item.stop();
    await cleanup([conversation]);
  }
});

test.each([
  ["steer", "steer"],
  ["queue", "followUp"],
  [undefined, "followUp"],
] as const)(
  "delivery %s reaches a bot-name mailbox as deliverAs %s",
  async (delivery, deliverAs) => {
    process.env.SUPABASE_URL = url;
    process.env.SUPABASE_SECRET_KEY = secret;
    const lead = session("manager"),
      worker = session("worker-1", randomUUID(), [], false);
    const assignmentId = await claimedAssignment("worker-1");
    try {
      await lead.start();
      await worker.start();
      const sent = await lead.execute("send_agent_message", {
        ...intent("Change course", "worker-1"),
        assignment_id: assignmentId,
        ...(delivery ? { delivery } : {}),
      });
      const ref = sent.details.message_ref;
      await wait(() =>
        worker.messages.some((message) => message.details.message_ref.id === ref.id),
      );
      assert.equal(worker.messages.at(-1)!.options?.deliverAs, deliverAs);
    } finally {
      await worker.stop();
      await lead.stop();
      await cleanup([lead.id]);
    }
  },
);

test("mail routing: workers reach only manager and workers are mailed only about assignments they claimed", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const assignmentId = await claimedAssignment("worker-1");
  const manager = session("manager"),
    worker = session("worker-1"),
    conversations: string[] = [];
  const stored = async (conversation: string) =>
    ok(await db.from("agent_messages").select("recipient").eq("conversation_id", conversation));
  try {
    await manager.start();
    await worker.start();
    conversations.push(manager.id, worker.id);

    await assert.rejects(
      manager.execute("send_agent_message", intent("Do the phone task", "worker-1")),
      /assignment/,
    );
    await assert.rejects(
      manager.execute("send_agent_message", {
        ...intent("Do the phone task", "worker-2"),
        assignment_id: assignmentId,
      }),
      /not claimed by worker-2/,
    );
    await assert.rejects(
      manager.execute("send_agent_message", {
        ...intent("Do the phone task", "worker-1"),
        assignment_id: "unknown",
      }),
      /not claimed by worker-1/,
    );
    assert.deepEqual(await stored(manager.id), []);

    const followUp = await manager.execute("send_agent_message", {
      ...intent("Use the staging account", "worker-1"),
      assignment_id: assignmentId,
      delivery: "steer",
    });
    assert.equal((await row(followUp.details.message_ref)).recipient, "worker-1");

    await assert.rejects(
      worker.execute("send_agent_message", intent("Question", "cos")),
      /manager/,
    );
    await assert.rejects(
      worker.execute("send_agent_message", intent("Question", "worker-2")),
      /manager/,
    );
    assert.deepEqual(await stored(worker.id), []);
    const toManager = await worker.execute("send_agent_message", intent("Question", "manager"));
    assert.equal((await row(toManager.details.message_ref)).recipient, "manager");
    const toCos = await manager.execute("send_agent_message", intent("Status", "cos"));
    assert.equal((await row(toCos.details.message_ref)).recipient, "cos");
  } finally {
    await manager.stop();
    await worker.stop();
    await cleanup(conversations);
  }
});

// CoS owner updates (FIS-217). Rows are stored directly; the model is stubbed by branch entries.
const store = async (
  sender: string,
  recipient: string,
  conversation: string,
  body: MessageContent,
  dueMinutes: number | null = null,
) =>
  ok(
    await db
      .rpc("agent_mail_send", {
        p_sender_role: sender,
        p_recipient_role: recipient,
        p_conversation_id: conversation,
        p_message_type: "chat",
        p_content: body,
        p_response_due_minutes: dueMinutes,
      })
      .single<Message>(),
  );
const storeReply = async (sender: string, parent: Message, body: MessageContent) => {
  ok(
    await db.rpc("agent_mail_read", {
      p_recipient_role: sender,
      p_conversation_id: parent.conversation_id,
      p_message_id: parent.id,
    }),
  );
  return ok(
    await db
      .rpc("agent_mail_reply", {
        p_sender_role: sender,
        p_parent_conversation_id: parent.conversation_id,
        p_parent_id: parent.id,
        p_message_type: "chat",
        p_content: body,
        p_response_due_minutes: null,
      })
      .single<Message>(),
  );
};
// Opens a CoS commission to Manager and records Manager's in_progress reply.
async function commission(conversation: string, requirements = ["Ship the change"]) {
  const origin = await store(
    "cos",
    "manager",
    conversation,
    requestContent("Ship", requirements),
    10,
  );
  const progress = await storeReply(
    "manager",
    origin,
    content("Started", { result: { state: "in_progress", checks: [] } }),
  );
  return { origin, progress, requirements };
}
type Session = ReturnType<typeof session>;
async function delivered(cos: Session, message: Message) {
  await wait(() => cos.messages.some((item) => item.details.message_ref.id === message.id));
  await wait(async () => (await row(reference(message))).status === "read");
  const delivery = cos.messages.find((item) => item.details.message_ref.id === message.id)!;
  const parsed = JSON.parse(delivery.content) as { owner_update?: string };
  assert.equal(parsed.owner_update, delivery.details.owner_update);
  return delivery.details.owner_update;
}
const ownerLedger = (cos: Session) =>
  cos.entries.flatMap((entry) =>
    entry.type === "custom" && entry.customType === "agent-mail-owner-update"
      ? [entry.data as { commission: string; handled: string; message_ref: MessageReference }]
      : [],
  );
const boundaryTypes = (boundary: BoundaryResult | void) =>
  (boundary?.entries ?? []).map((entry) =>
    entry.type === "custom_message" ? entry.customType : entry.type,
  );
const say = (cos: Session, text: string) =>
  cos.entries.push({
    type: "message",
    message: { role: "assistant", content: [{ type: "text", text }] },
  });
// The extension only injects mail deliveries and never sends owner messages itself.
function assertNoExtraSends(...sessions: Session[]) {
  for (const item of sessions) {
    assert.ok(item.messages.every((message) => message.customType === "agent-mail"));
    assert.equal(item.tools.has("telegram_message"), false);
  }
}
const blockedContent = (blocker: string) =>
  content("Blocked", { result: { state: "blocked", checks: [], blocker } });

test.each([
  ["complete", (requirements: string[]) => completedContent("Verified", requirements)],
  ["blocked", () => blockedContent("Staging credentials expired")],
] as const)(
  "CoS reports a %s transition once, without duplicates or restart re-reports",
  async (_state, outcome) => {
    process.env.SUPABASE_URL = url;
    process.env.SUPABASE_SECRET_KEY = secret;
    const conversation = randomUUID(),
      cos = session("cos"),
      sessions = [cos];
    try {
      const { origin, progress, requirements } = await commission(conversation);
      const result = await store("manager", "cos", conversation, {
        ...outcome(requirements),
        related_messages: [reference(progress)],
      });
      await cos.start();
      assert.equal(await delivered(cos, progress), "none");
      assert.equal(await delivered(cos, result), "report");

      const correction = await cos.settle();
      assert.equal(correction?.continue, true);
      assert.deepEqual(boundaryTypes(correction), ["agent-mail-owner-update-required"]);
      assert.deepEqual(ownerLedger(cos), []);
      say(cos, "Manager reports the outcome with evidence.");
      assert.equal(await cos.settle(), undefined);
      const ledger = ownerLedger(cos);
      assert.equal(ledger.length, 1);
      assert.equal(ledger[0].handled, "reported");
      assert.equal(ledger[0].commission, `${origin.conversation_id}:${origin.id}`);
      assert.deepEqual(ledger[0].message_ref, reference(result));

      // Duplicate outcome for the same commission.
      const duplicate = await store("manager", "cos", conversation, {
        ...outcome(requirements),
        related_messages: [reference(progress)],
      });
      assert.equal(await delivered(cos, duplicate), "already_reported");
      assert.equal(await cos.settle(), undefined);
      assert.equal(ownerLedger(cos).length, 1);

      // Restart: the ledger is restored from session entries.
      await cos.stop();
      const resumed = session("cos", cos.id, cos.entries);
      sessions.push(resumed);
      await resumed.start();
      const recovered = await store("manager", "cos", conversation, {
        ...outcome(requirements),
        related_messages: [reference(origin)],
      });
      assert.equal(await delivered(resumed, recovered), "already_reported");
      assert.equal(await resumed.settle(), undefined);
      assert.equal(ownerLedger(resumed).length, 1);
      assert.deepEqual(cos.notices, []);
      assertNoExtraSends(cos, resumed);
    } finally {
      for (const item of sessions.reverse()) await item.stop();
      await cleanup([conversation]);
    }
  },
);

test("CoS respects an owner opt-out after one owner-update correction", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const conversation = randomUUID(),
    cos = session("cos");
  try {
    const { progress, requirements } = await commission(conversation);
    const result = await store("manager", "cos", conversation, {
      ...completedContent("Verified", requirements),
      related_messages: [reference(progress)],
    });
    await cos.start();
    assert.equal(await delivered(cos, result), "report");
    say(cos, "<!-- internal -->");
    assert.deepEqual(boundaryTypes(await cos.settle()), ["agent-mail-owner-update-required"]);
    say(cos, " <!-- internal --> ");
    assert.equal(await cos.settle(), undefined);
    assert.deepEqual(
      ownerLedger(cos).map((entry) => entry.handled),
      ["withheld"],
    );
    assert.equal(await cos.settle(), undefined);
    assert.equal(ownerLedger(cos).length, 1);
    assert.deepEqual(cos.notices, []);
    assertNoExtraSends(cos);
  } finally {
    await cos.stop();
    await cleanup([conversation]);
  }
});

test("routine mail and decision requests stay internal for CoS while FIS-211 guards still apply", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const conversation = randomUUID(),
    cos = session("cos");
  const requirements = ["Owner approves the release", "Owner names the window"];
  try {
    const { progress } = await commission(conversation);
    const chat = await store("manager", "cos", conversation, content("FYI"));
    const decision = await store(
      "manager",
      "cos",
      conversation,
      requestContent("Approve release?", requirements),
      10,
    );
    await cos.start();
    for (const message of [progress, chat, decision])
      assert.equal(await delivered(cos, message), "none");

    // The existing reply-required guard fires; no owner-update correction is added.
    say(cos, "<!-- internal -->");
    assert.deepEqual(boundaryTypes(await cos.settle()), ["agent-mail-reply-required"]);
    await assert.rejects(
      cos.execute("reply_agent_message", {
        parent: reference(decision),
        message_type: "chat",
        content: completedContent("Approved", [requirements[0]]),
        reply_expectation: null,
      }),
      /Owner names the window/,
    );
    await cos.execute("reply_agent_message", {
      parent: reference(decision),
      message_type: "chat",
      content: content("Awaiting owner", { result: { state: "in_progress", checks: [] } }),
      reply_expectation: null,
    });
    const stored = await row(reference(decision));
    assert.equal(stored.status, "replied");
    say(cos, "<!-- internal -->");
    assert.equal(await cos.settle(), undefined);
    assert.deepEqual(ownerLedger(cos), []);
    assertNoExtraSends(cos);
  } finally {
    await cos.stop();
    await cleanup([conversation]);
  }
});

test("a manager receiving worker results gets no owner_update and no owner guard", async () => {
  process.env.SUPABASE_URL = url;
  process.env.SUPABASE_SECRET_KEY = secret;
  const conversation = randomUUID(),
    lead = session("manager");
  try {
    const results = [
      await store("worker-1", "manager", conversation, completedContent("Done")),
      await store("worker-1", "manager", conversation, blockedContent("No device")),
    ];
    await lead.start();
    for (const message of results) {
      await wait(() => lead.messages.some((item) => item.details.message_ref.id === message.id));
      const delivery = lead.messages.find((item) => item.details.message_ref.id === message.id)!;
      assert.equal("owner_update" in delivery.details, false);
      assert.equal("owner_update" in (JSON.parse(delivery.content) as object), false);
    }
    assert.equal(await lead.settle(), undefined);
    assert.deepEqual(ownerLedger(lead), []);
    assertNoExtraSends(lead);
  } finally {
    await lead.stop();
    await cleanup([conversation]);
  }
});

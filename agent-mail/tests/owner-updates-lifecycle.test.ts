// Unit lifecycle tests for the CoS owner-update flow in index.ts, driven through a fake pi
// runtime and an in-memory Supabase client. No network, Docker, or real Supabase.
// The fake mirrors the SQL status rules (created -> read -> replied; read is idempotent and
// returns a boolean; reply requires the parent to be "read" and addressed to the sender).
// The Docker integration suite remains the source of truth for database behaviour.
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { afterEach, beforeEach, describe, test, vi } from "vitest";
import type {
  BoundaryResult,
  ExtensionAPI,
  ExtensionContext,
} from "@earendil-works/pi-coding-agent";
import extension from "../index.ts";
import { OWNER_UPDATE_ENTRY } from "../owner-updates.ts";
import {
  referenceKey,
  type Message,
  type MessageContent,
  type MessageReference,
} from "../schemas.ts";
import { completedContent, content, requestContent } from "./fixtures.ts";

type Row = Message;
type Result<T> = { data: T | null; error: { message: string } | null };

const fake = vi.hoisted(() => {
  const RECONCILE_FILTER = "status.eq.created,and(status.eq.read,response_due.not.is.null)";
  const rows: Row[] = [];
  const channels = new Set<{ recipient: string; handler: () => void }>();
  let clock = 0;
  const now = () => new Date(Date.UTC(2026, 0, 1) + ++clock * 1000).toISOString();
  const ok = <T>(data: T): Result<T> => ({ data, error: null });
  const fail = (message: string): Result<never> => ({ data: null, error: { message } });
  const clone = <T>(value: T): T => structuredClone(value);

  function insert(fields: {
    conversation_id: string;
    sender: string;
    recipient: string;
    message_type: Row["message_type"];
    content: Row["content"];
    delivery?: Row["delivery"];
    in_reply_to: string | null;
    response_due_minutes: number | null;
  }): Row {
    const created_at = now();
    const row: Row = {
      conversation_id: fields.conversation_id,
      id: randomUUID().replace(/-/g, "").slice(0, 12),
      sender: fields.sender,
      recipient: fields.recipient,
      message_type: fields.message_type,
      content: clone(fields.content),
      delivery: fields.delivery ?? "queue",
      status: "created",
      in_reply_to: fields.in_reply_to,
      response_due:
        fields.response_due_minutes === null
          ? null
          : new Date(Date.parse(created_at) + fields.response_due_minutes * 60_000).toISOString(),
      created_at,
      read_at: null,
      replied_at: null,
    };
    rows.push(row);
    for (const channel of channels) if (channel.recipient === row.recipient) channel.handler();
    return clone(row);
  }
  const find = (ref: MessageReference) =>
    rows.find((row) => row.conversation_id === ref.conversation_id && row.id === ref.id);

  // Edge function operations used by the extension: send, reply, read.
  function mail(body: Record<string, unknown>): Result<unknown> {
    switch (body.operation) {
      case "send":
        return ok(
          insert({
            conversation_id: body.conversation_id as string,
            sender: body.sender_role as string,
            recipient: body.recipient_role as string,
            message_type: body.message_type as Row["message_type"],
            content: body.content as Row["content"],
            delivery: body.delivery as Row["delivery"] | undefined,
            in_reply_to: null,
            response_due_minutes: body.response_due_minutes as number | null,
          }),
        );
      case "reply": {
        const parent = find(body.parent as MessageReference);
        if (!parent || parent.recipient !== body.sender_role || parent.status !== "read")
          return fail("Reply parent is not accepted or already answered");
        parent.status = "replied";
        parent.replied_at = now();
        return ok(
          insert({
            conversation_id: parent.conversation_id,
            sender: body.sender_role,
            recipient: parent.sender,
            message_type: body.message_type as Row["message_type"],
            content: body.content as Row["content"],
            in_reply_to: parent.id,
            response_due_minutes: body.response_due_minutes as number | null,
          }),
        );
      }
      case "read": {
        const row = find(body.message_ref as MessageReference);
        if (!row || row.recipient !== body.recipient_role) return fail("Message not found");
        if (row.status !== "created") return ok(false);
        row.status = "read";
        row.read_at = now();
        return ok(true);
      }
      default:
        return fail(`Unsupported operation ${String(body.operation)}`);
    }
  }

  function query() {
    const filters: ((row: Row) => boolean)[] = [];
    const orders: (keyof Row)[] = [];
    const matching = () => rows.filter((row) => filters.every((filter) => filter(row)));
    const builder = {
      select: (_columns: string) => builder,
      eq(column: keyof Row, value: unknown) {
        filters.push((row) => row[column] === value);
        return builder;
      },
      or(expression: string) {
        if (expression !== RECONCILE_FILTER) throw new Error(`Unexpected filter ${expression}`);
        filters.push(
          (row) => row.status === "created" || (row.status === "read" && row.response_due !== null),
        );
        return builder;
      },
      order(column: keyof Row) {
        orders.push(column);
        return builder;
      },
      range(from: number, to: number) {
        // Ordered columns are strings; non-strings (null) sort by their JSON text.
        const text = (value: unknown) =>
          typeof value === "string" ? value : JSON.stringify(value);
        const sorted = matching().sort((a, b) => {
          for (const column of orders) {
            const order = text(a[column]).localeCompare(text(b[column]));
            if (order) return order;
          }
          return 0;
        });
        return Promise.resolve(ok(clone(sorted.slice(from, to + 1))));
      },
      single() {
        const found = matching();
        return Promise.resolve(
          found.length === 1 ? ok(clone(found[0])) : fail("Expected exactly one row"),
        );
      },
    };
    return builder;
  }

  function client() {
    return {
      functions: {
        invoke: (name: string, { body }: { body: Record<string, unknown> }) => {
          if (name !== "agent-mail")
            return Promise.reject(new Error(`Unexpected function ${name}`));
          const result = mail(body);
          return Promise.resolve(
            result.error ? result : { data: { data: result.data }, error: null },
          );
        },
      },
      from(table: string) {
        if (table !== "agent_messages") throw new Error(`Unexpected table ${table}`);
        return query();
      },
      channel(_name: string) {
        let entry: { recipient: string; handler: () => void } | undefined;
        const channel = {
          on(_type: string, filter: { filter: string }, handler: () => void) {
            entry = { recipient: filter.filter.replace(/^recipient=eq\./, ""), handler };
            return channel;
          },
          subscribe(callback: (state: string) => void) {
            if (entry) channels.add(entry);
            callback("SUBSCRIBED");
            return channel;
          },
          remove() {
            if (entry) channels.delete(entry);
          },
        };
        return channel;
      },
      removeChannel(channel: { remove: () => void }) {
        channel.remove();
        return Promise.resolve("ok");
      },
    };
  }

  return {
    rows,
    mail,
    client,
    find,
    reset() {
      rows.length = 0;
      channels.clear();
    },
  };
});

vi.mock("@supabase/supabase-js", async (importOriginal) => {
  const original = await importOriginal<typeof import("@supabase/supabase-js")>();
  return { ...original, createClient: () => fake.client() };
});

type Delivery = {
  customType: string;
  content: string;
  display: boolean;
  details: { message_ref: MessageReference; owner_update?: string };
};
type Entry =
  | { type: "custom_message"; customType: string; content: string; details: unknown }
  | { type: "custom"; customType: string; data: unknown }
  | {
      type: "message";
      message: { role: "assistant"; content: { type: "text"; text: string }[]; stopReason: string };
    };
type Handler = (event?: unknown, context?: ExtensionContext) => Promise<unknown>;
type LedgerData = {
  commission: string;
  fingerprint: string;
  message_ref: MessageReference;
  handled: "reported" | "withheld";
};

const sessions: { stop: () => Promise<unknown> }[] = [];

// Same shape as the integration harness: a fake pi plus a session manager over `entries`.
function session(role: string, entries: Entry[] = []) {
  process.env.AGENT_ID = role;
  const handlers = new Map<string, Handler>();
  const messages: Delivery[] = [];
  const ctx = {
    sessionManager: { getSessionId: () => randomUUID(), getBranch: () => entries },
    ui: { notify: vi.fn() },
  } as unknown as ExtensionContext;
  const pi = {
    on(name: string, handler: Handler) {
      handlers.set(name, handler);
    },
    registerTool: vi.fn(),
    appendEntry: vi.fn((customType: string, data: unknown) => {
      entries.push({ type: "custom", customType, data });
    }),
    sendMessage: vi.fn((message: Delivery) => {
      messages.push(message);
    }),
  };
  extension(pi as unknown as ExtensionAPI);
  const stop = () => handlers.get("session_shutdown")!();
  sessions.push({ stop });
  return {
    pi,
    entries,
    messages,
    // Pi appends the custom message to the branch, then emits message_start.
    accept: async (message: Delivery) => {
      entries.push({
        type: "custom_message",
        customType: message.customType,
        content: message.content,
        details: message.details,
      });
      await handlers.get("message_start")!({ message: { role: "custom", ...message } });
    },
    say: (text: string) =>
      entries.push({
        type: "message",
        message: { role: "assistant", content: [{ type: "text", text }], stopReason: "stop" },
      }),
    settle: () =>
      handlers.get("agent_before_settle")!(
        { outcome: "completed" },
        ctx,
      ) as Promise<BoundaryResult | void>,
    start: async () => {
      await handlers.get("session_start")!({}, ctx);
      await flush();
    },
    stop,
    ledger: () =>
      pi.appendEntry.mock.calls
        .filter(([customType]) => customType === OWNER_UPDATE_ENTRY)
        .map(([, data]) => data as LedgerData),
  };
}

// Lets queued reconciles, realtime notifications and acknowledgements finish.
async function flush() {
  for (let i = 0; i < 20; i++) await new Promise((resolve) => setImmediate(resolve));
}

// Commission from cos to manager, accepted by manager so it can be replied to.
function commission() {
  const row = fake.mail({
    operation: "send",
    sender_role: "cos",
    recipient_role: "manager",
    conversation_id: randomUUID(),
    message_type: "chat",
    content: requestContent("Ship it", ["Verify the result"]),
    response_due_minutes: 20,
  }).data as Row;
  assert.equal(
    fake.mail({ operation: "read", recipient_role: "manager", message_ref: ref(row) }).data,
    true,
  );
  return ref(row);
}
const ref = (row: Row): MessageReference => ({ conversation_id: row.conversation_id, id: row.id });
const reply = (sender: string, parent: MessageReference, body: MessageContent) =>
  fake.mail({
    operation: "reply",
    sender_role: sender,
    parent,
    message_type: "chat",
    content: body,
    response_due_minutes: null,
  }).data as Row;
const send = (sender: string, recipient: string, body: MessageContent) =>
  fake.mail({
    operation: "send",
    sender_role: sender,
    recipient_role: recipient,
    conversation_id: randomUUID(),
    message_type: "chat",
    content: body,
    response_due_minutes: null,
  }).data as Row;
const blocked = content("Blocked", {
  result: { state: "blocked", checks: [], blocker: "Missing credentials" },
});
const inProgress = content("Working", { result: { state: "in_progress", checks: [] } });
const ownerUpdateOf = (message: Delivery) => ({
  details: message.details.owner_update,
  envelope: (JSON.parse(message.content) as { owner_update?: string }).owner_update,
});
const customTypes = (result: BoundaryResult | void) =>
  (result?.entries ?? []).map((entry) => ("customType" in entry ? entry.customType : entry.type));
const onlyMailDeliveries = (messages: Delivery[]) =>
  assert.ok(messages.every((message) => message.customType === "agent-mail"));

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  process.env.SUPABASE_URL = "http://supabase.invalid";
  process.env.SUPABASE_SECRET_KEY = "test-secret";
  fake.reset();
});
afterEach(async () => {
  for (const { stop } of sessions.splice(0)) await stop();
  vi.useRealTimers();
});

describe("CoS delivery", () => {
  test.each([
    ["complete reply", "report", () => reply("manager", commission(), completedContent("Done"))],
    ["blocked reply", "report", () => reply("manager", commission(), blocked)],
    ["in_progress reply", "none", () => reply("manager", commission(), inProgress)],
    ["plain chat", "none", () => send("manager", "cos", content("FYI"))],
  ] as const)("manager %s -> owner_update %s", async (_name, expected, deliver) => {
    const row = deliver();
    const cos = session("cos");
    await cos.start();
    assert.equal(cos.pi.sendMessage.mock.calls.length, 1);
    const [message] = cos.messages;
    assert.equal(message.customType, "agent-mail");
    assert.deepEqual(message.details.message_ref, ref(row));
    assert.deepEqual(ownerUpdateOf(message), { details: expected, envelope: expected });
  });

  test("message_start acknowledges the delivered row as read", async () => {
    const row = reply("manager", commission(), completedContent("Done"));
    const cos = session("cos");
    await cos.start();
    assert.equal(fake.find(ref(row))?.status, "created");
    await cos.accept(cos.messages[0]);
    assert.equal(fake.find(ref(row))?.status, "read");
  });
});

describe("CoS settle", () => {
  test("report owed until owner-visible text, then ledger records reported", async () => {
    const parent = commission();
    const row = reply("manager", parent, completedContent("Done"));
    const cos = session("cos");
    await cos.start();
    await cos.accept(cos.messages[0]);

    const first = await cos.settle();
    assert.ok(first);
    assert.equal(first.continue, true);
    assert.deepEqual(customTypes(first), ["agent-mail-owner-update-required"]);
    assert.equal(cos.ledger().length, 0);

    cos.say("Shipped the fix.");
    assert.equal(await cos.settle(), undefined);
    assert.deepEqual(cos.ledger(), [
      {
        commission: referenceKey(parent),
        fingerprint: "complete",
        message_ref: ref(row),
        handled: "reported",
      },
    ]);
    assert.equal(await cos.settle(), undefined);
    assert.equal(cos.ledger().length, 1);
    assert.equal(cos.messages.length, 1);
    onlyMailDeliveries(cos.messages);
  });

  test("internal-only turns get one correction, then the update is withheld", async () => {
    reply("manager", commission(), completedContent("Done"));
    const cos = session("cos");
    await cos.start();
    await cos.accept(cos.messages[0]);

    cos.say("<!-- internal -->");
    const first = await cos.settle();
    assert.equal(first?.continue, true);
    assert.deepEqual(customTypes(first), ["agent-mail-owner-update-required"]);

    cos.say("<!-- internal -->");
    assert.equal(await cos.settle(), undefined);
    assert.deepEqual(
      cos.ledger().map((entry) => entry.handled),
      ["withheld"],
    );

    cos.say("<!-- internal -->");
    assert.equal(await cos.settle(), undefined);
    assert.equal(cos.ledger().length, 1);
    assert.equal(cos.messages.length, 1);
    onlyMailDeliveries(cos.messages);
  });
});

describe("CoS ledger dedupe", () => {
  test("a repeated complete for a reported commission is already_reported", async () => {
    const parent = commission();
    reply("manager", parent, completedContent("Done"));
    const cos = session("cos");
    await cos.start();
    await cos.accept(cos.messages[0]);
    cos.say("Shipped the fix.");
    assert.equal(await cos.settle(), undefined);

    // Related to the same commission, so it keys to the same ledger entry.
    const again = fake.mail({
      operation: "send",
      sender_role: "manager",
      recipient_role: "cos",
      conversation_id: randomUUID(),
      message_type: "chat",
      content: { ...completedContent("Done again"), related_messages: [parent] },
      response_due_minutes: null,
    }).data as Row;
    await flush();
    const delivered = cos.messages.find(
      (message) => referenceKey(message.details.message_ref) === referenceKey(ref(again)),
    );
    assert.ok(delivered);
    assert.deepEqual(ownerUpdateOf(delivered), {
      details: "already_reported",
      envelope: "already_reported",
    });
    onlyMailDeliveries(cos.messages);
  });

  test("restored ledger entries dedupe a complete after restart", async () => {
    const parent = commission();
    reply("manager", parent, completedContent("Done"));
    const first = session("cos");
    await first.start();
    await first.accept(first.messages[0]);
    first.say("Shipped the fix.");
    await first.settle();
    const ledgerEntries = first.entries.filter(
      (entry) => entry.type === "custom" && entry.customType === OWNER_UPDATE_ENTRY,
    );
    assert.equal(ledgerEntries.length, 1);
    await first.stop();

    const recovered = {
      ...completedContent("Done"),
      related_messages: [parent],
    };
    const resumed = session("cos", [...ledgerEntries]);
    const fresh = session("cos");
    send("manager", "cos", recovered);
    await resumed.start();
    assert.deepEqual(ownerUpdateOf(resumed.messages[0]), {
      details: "already_reported",
      envelope: "already_reported",
    });
    // Control: without the ledger entries the same transition is reported.
    await resumed.stop();
    await fresh.start();
    assert.deepEqual(ownerUpdateOf(fresh.messages[0]), { details: "report", envelope: "report" });
  });
});

describe("non-CoS isolation", () => {
  test.each([
    ["complete", completedContent("Done")],
    ["blocked", blocked],
  ] as const)("manager receiving worker %s has no owner_update", async (_name, body) => {
    send("worker-1", "manager", body);
    const manager = session("manager");
    await manager.start();
    assert.equal(manager.messages.length, 1);
    const [message] = manager.messages;
    assert.equal("owner_update" in message.details, false);
    assert.equal("owner_update" in JSON.parse(message.content), false);

    await manager.accept(message);
    manager.say("<!-- internal -->");
    const settled = await manager.settle();
    assert.equal(customTypes(settled).includes("agent-mail-owner-update-required"), false);
    assert.equal(manager.ledger().length, 0);
  });
});

// Herald is a separate package; these rows copy its wire shape (sender "herald", flat
// {project, objective, body}, no reply obligation). Completion kinds are mapped into the
// existing content, so receipt needs no new handling and never reaches Telegram or the ledger.
describe("Herald mail receipt", () => {
  const header = "[Herald job=demo id=job_1 run=run_1 drill=demo kind=script]";
  const structured = JSON.stringify({ q: 'say "hi"\\n', lines: "a\nb", uni: "✅ 🚀 中" });
  const mapped = {
    message: { project: "atlas", objective: "Herald: demo (demo)", body: `${header}\nAll green.` },
    command: { project: "atlas", objective: "Recheck PR 12", body: `${header}\n${structured}` },
  };
  const sendHerald = (recipient: string, body: Record<string, unknown>, delivery = "queue") =>
    fake.mail({
      operation: "send",
      sender_role: "herald",
      recipient_role: recipient,
      conversation_id: randomUUID(),
      message_type: "chat",
      content: body,
      delivery,
      response_due_minutes: null,
    }).data as Row;

  test.each([
    ["message", "cos", "queue"],
    ["command", "cos", "steer"],
    ["message", "manager", "steer"],
    ["command", "manager", "queue"],
  ] as const)(
    "%s mail to %s (%s) is delivered once to the intended role with content intact",
    async (kind, recipient, delivery) => {
      const other = recipient === "cos" ? "manager" : "cos";
      const row = sendHerald(recipient, mapped[kind], delivery);
      const bystander = session(other);
      await bystander.start();
      assert.equal(bystander.messages.length, 0);
      const target = session(recipient);
      await target.start();

      assert.equal(target.messages.length, 1);
      const [message] = target.messages;
      assert.deepEqual(message.details.message_ref, ref(row));
      const packed = JSON.parse(message.content) as {
        sender: string;
        recipient: string;
        message_type: string;
        response_due: string | null;
        in_reply_to: unknown;
        content: Record<string, unknown>;
        owner_update?: string;
      };
      assert.equal(packed.sender, "herald");
      assert.equal(packed.recipient, recipient);
      assert.equal(packed.message_type, "chat");
      assert.equal(packed.response_due, null);
      assert.equal(packed.in_reply_to, null);
      assert.deepEqual(packed.content, mapped[kind]);
      assert.equal(packed.owner_update, recipient === "cos" ? "none" : undefined);
      assert.equal(message.details.owner_update, recipient === "cos" ? "none" : undefined);
      assert.deepEqual((target.pi.sendMessage.mock.calls[0] as unknown[])[1], {
        triggerTurn: true,
        deliverAs: delivery === "steer" ? "steer" : "followUp",
      });

      await target.accept(message);
      assert.equal(fake.find(ref(row))?.status, "read");
    },
  );

  test.each(["message", "command"] as const)(
    "CoS settles a %s mail with no owner-update obligation or forced turn",
    async (kind) => {
      sendHerald("cos", mapped[kind]);
      const cos = session("cos");
      await cos.start();
      await cos.accept(cos.messages[0]);
      cos.say("<!-- internal -->");

      assert.equal(await cos.settle(), undefined);
      assert.equal(cos.ledger().length, 0);
      onlyMailDeliveries(cos.messages);
    },
  );

  test.each([
    ["a native kind field", { kind: "command" }],
    ["a native context field", { context: { a: 1 } }],
  ])("a Herald row with %s is not delivered", async (_name, extra) => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    try {
      sendHerald("manager", { ...mapped.command, ...extra });
      const manager = session("manager");
      await manager.start();
      assert.equal(manager.messages.length, 0);
    } finally {
      quiet.mockRestore();
    }
  });
});

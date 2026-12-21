import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { test } from "vitest";
import {
  envelope,
  ReplyArguments,
  SendArguments,
  sendRequest,
  replyRequest,
  StoredMessage,
  validate,
  type Message,
} from "../schemas.ts";
import { content, completedContent, requestContent } from "./fixtures.ts";
import { validateCoverage } from "../content.ts";

const agent = { role: "cos" as const, sessionId: randomUUID() };
const intent = {
  recipient: "manager",
  message_type: "chat",
  content: content("Review the design"),
  reply_expectation: null,
};

test("final send and reply validation accepts bounded memory briefs and rejects oversized post-hook content", () => {
  const prepared = requestContent("Compare calendar tooling");
  prepared.body = `memory-context:ready; confirmed owner constraint: minimize ongoing maintenance; memory:${"a".repeat(64)}`;
  const send = { ...intent, content: prepared, reply_expectation: { window: "medium" } };
  assert.equal(sendRequest(agent, send).content.body, prepared.body);
  const reply = {
    parent: { conversation_id: randomUUID(), id: "a7c91e3b4d62" },
    message_type: "chat",
    content: prepared,
    reply_expectation: { window: "medium" },
  };
  assert.equal(replyRequest(agent, reply).content.body, prepared.body);
  prepared.body = "x".repeat(4001);
  assert.throws(() => sendRequest(agent, send));
  assert.throws(() => replyRequest(agent, reply));
});

test("LLM expectations translate to offsets; runtime owns identity and conversation", () => {
  for (const [window, minutes] of [
    [null, null],
    ["short", 5],
    ["medium", 10],
    ["long", 20],
  ]) {
    const request = sendRequest(agent, {
      ...intent,
      reply_expectation: window === null ? null : { window },
    });
    assert.equal(request.response_due_minutes, minutes);
    assert.equal(request.sender_role, "cos");
    assert.equal(request.conversation_id, agent.sessionId);
    assert.ok(!("response_due" in request));
    assert.ok(!("reply_expectation" in request));
  }
});

test("strict LLM schemas reject malformed, coerced, omitted and injected fields", () => {
  for (const bad of [
    { ...intent, recipient: "bad name" },
    { ...intent, recipient: agent.role },
    { ...intent, sender_role: "manager" },
    { ...intent, response_due: "tomorrow" },
    { ...intent, reply_expectation: { window: 5 } },
    { ...intent, reply_expectation: { window: "urgent" } },
    { ...intent, reply_expectation: { window: "short", expects_reply: false } },
    { ...intent, content: "plain text" },
    { ...intent, content: { content: 42 } },
    { ...intent, content: { content: " \n" } },
    { ...intent, content: { content: "x".repeat(16001) } },
    { ...intent, content: { content: "Valid", extra: true } },
    { ...intent, content: { ...intent.content, objective: " \n" } },
    { ...intent, content: { ...intent.content, objective: "x".repeat(2001) } },
    { ...intent, content: { ...intent.content, project: "" } },
    { ...intent, content: { ...intent.content, subject: "Invented title" } },
    { ...intent, content: { ...intent.content, kind: "technical_request" } },
    { ...intent, content: { ...intent.content, requirements: [" "] } },
    { ...intent, content: { ...intent.content, result: { state: "complete" } } },
    { recipient: "manager", message_type: "chat", content: { content: "missing expectation" } },
  ])
    assert.throws(() => sendRequest(agent, bad));
  assert.equal(validate(SendArguments, intent).reply_expectation, null);
});

test("reply requires a composite reference and transports no new conversation or recipient", () => {
  const parent = { conversation_id: randomUUID(), id: "a7c91e3b4d62" };
  const args = {
    parent,
    message_type: "chat",
    content: content("Answer"),
    reply_expectation: { window: "long" },
  };
  const request = replyRequest(agent, args);
  assert.deepEqual(request.parent, parent);
  assert.equal(request.response_due_minutes, 20);
  assert.ok(!("recipient_role" in request));
  assert.ok(!("conversation_id" in request));
  for (const badParent of [
    { id: parent.id },
    { conversation_id: "cos", id: parent.id },
    { conversation_id: parent.conversation_id, id: randomUUID() },
  ]) {
    assert.throws(() => validate(ReplyArguments, { ...args, parent: badParent }));
  }
});

test("injected JSON includes current and parent composite references", () => {
  const message: Message = {
    conversation_id: randomUUID(),
    id: "b8d02f4c5e73",
    in_reply_to: "a7c91e3b4d62",
    sender: "manager",
    recipient: "cos",
    message_type: "chat",
    delivery: "queue",
    content: content("Answer"),
    response_due: null,
    created_at: "2026-09-30T12:00:00Z",
    status: "created",
    read_at: null,
    replied_at: null,
  };
  const packed = envelope(message);
  assert.deepEqual(packed.message_ref, {
    conversation_id: message.conversation_id,
    id: message.id,
  });
  assert.deepEqual(packed.in_reply_to, {
    conversation_id: message.conversation_id,
    id: message.in_reply_to,
  });
  assert.equal(packed.response_due, null);
  assert.equal(envelope({ ...message, in_reply_to: null }).in_reply_to, null);
});

// Herald (a separate package) mails a flat {project, objective, body?} chat from sender "herald".
// These rows are package-local, contract-faithful copies of that wire shape; both Herald
// completion kinds map into the existing strict content, with no native kind/intent field.
const heraldRow = (heraldContent: Record<string, unknown>): Record<string, unknown> => ({
  conversation_id: randomUUID(),
  id: "c9e13a5d6f84",
  sender: "herald",
  recipient: "manager",
  message_type: "chat",
  delivery: "steer",
  content: heraldContent,
  status: "created",
  in_reply_to: null,
  response_due: null,
  created_at: "2026-12-21T10:00:00Z",
  read_at: null,
  replied_at: null,
});
const header = "[Herald job=demo id=job_1 run=run_1 drill=demo kind=script]";
const context = JSON.stringify({ q: 'say "hi"\\n', lines: "a\nb", uni: "✅ 🚀 中" });

test.each([
  [
    "message",
    { project: "atlas", objective: "Herald: demo (demo)", body: `${header}\nAll green.` },
  ],
  ["command", { project: "atlas", objective: "Recheck PR 12", body: `${header}\n${context}` }],
  ["command without context", { project: "atlas", objective: "Recheck PR 12", body: header }],
  [
    "limits (UTF-16 units)",
    {
      project: "p".repeat(200),
      objective: "o".repeat(2000),
      body: `${header}\n${"🚀".repeat(1950)}`,
    },
  ],
])(
  "Herald %s mail satisfies the strict stored contract and keeps its body",
  (_name, heraldContent) => {
    const row = validate(StoredMessage, heraldRow(heraldContent));
    assert.deepEqual(envelope(row).content, heraldContent);
    const wire = JSON.parse(JSON.stringify(envelope(row))) as { content: { body: string } };
    assert.equal(wire.content.body, heraldContent.body);
    assert.equal(envelope(row).response_due, null);
  },
);

test.each([
  ["a native kind field", { kind: "command" }],
  ["a native intent field", { intent: "command" }],
  ["a native context field", { context: { a: 1 } }],
  ["an over-long body", { body: "x".repeat(4001) }],
  ["an over-long objective", { objective: "o".repeat(2001) }],
])("stored contract still rejects Herald content with %s", (_name, extra) => {
  const heraldContent = { project: "atlas", objective: "Recheck PR 12", body: header, ...extra };
  assert.throws(() => envelope(validate(StoredMessage, heraldRow(heraldContent))));
});

test("one role-independent schema requires explicit requests and evidence-backed completion", () => {
  const ask = {
    ...intent,
    content: requestContent("Assess feasibility", ["Use existing infrastructure"]),
  };
  assert.throws(() => sendRequest(agent, ask), /requires a non-null reply_expectation/);
  assert.ok(sendRequest(agent, { ...ask, reply_expectation: { window: "medium" } }));
  const done = completedContent("Investigation complete", ["Use existing infrastructure"]);
  assert.ok(sendRequest(agent, { ...intent, content: done }));
  assert.ok(
    sendRequest({ ...agent, role: "manager" }, { ...intent, recipient: "cos", content: done }),
  );
  validateCoverage(done, [ask.content]);
  assert.throws(() =>
    validateCoverage({ ...done, result: { state: "complete", checks: [] } }, [ask.content]),
  );
  assert.throws(
    () =>
      validateCoverage(done, [
        requestContent("Assess", ["Use existing infrastructure", "A missing expectation"]),
      ]),
    /missing expectation/,
  );
  for (const bad of [
    content("Blocked", { result: { state: "blocked", checks: [] } }),
    {
      ...done,
      result: { ...done.result!, checks: [{ ...done.result!.checks[0], result: "failed" }] },
    },
    { ...done, result: { ...done.result!, checks: [{ req: 1, result: "passed" }] } },
    content("Oversized", { body: "x".repeat(4001) }),
  ])
    assert.throws(() => sendRequest(agent, { ...intent, content: bad }));
});

test("recipients are bot names and delivery is limited to queue or steer", () => {
  const base = { message_type: "chat", content: content("Hello"), reply_expectation: null };
  for (const recipient of ["worker-1", "manager", "cos"])
    assert.doesNotThrow(() => validate(SendArguments, { ...base, recipient }));
  for (const delivery of ["queue", "steer"])
    assert.equal(
      sendRequest(agent, { ...base, recipient: "worker-1", delivery }).delivery,
      delivery,
    );
  for (const bad of [
    { recipient: "bad name" },
    { recipient: "" },
    { recipient: "w", delivery: "now" },
  ])
    assert.throws(() => sendRequest(agent, { ...base, ...bad }));
  assert.throws(() => sendRequest(agent, { ...base, recipient: agent.role }));
});

test("assignment_id is accepted on send and never forwarded to the server", () => {
  const request = sendRequest(agent, { ...intent, recipient: "worker-1", assignment_id: "a1" });
  assert.equal("assignment_id" in request, false);
});

const FILE_PATH = "assignment-files/assignments/0a1b2c3d/report.pdf";
const withSources = (sources: unknown) => ({
  ...intent,
  content: { ...content("Read this"), sources },
});

test.each([
  [[{ kind: "web_cache", id: "R1", origin: "https://x.test/a" }]],
  [[{ kind: "doc_cache", id: "0123456789abcdef", origin: "/home/o/a.pdf", title: "Spec" }]],
  [
    [
      {
        kind: "snippet",
        id: "abc123def456",
        origin: "/vault/snippet/small-steps.md",
        title: "Small steps",
      },
    ],
  ],
  [[{ kind: "url", origin: "https://x.test/a" }]],
  [[{ kind: "file", origin: "/home/o/photo.jpg" }]],
  [[{ kind: "assignment_file", id: FILE_PATH, assignment_id: "0a1b2c3d", title: "report.pdf" }]],
])("sources accept each kind: %j", (sources) => {
  assert.deepEqual(sendRequest(agent, withSources(sources)).content.sources, sources);
});

test.each([
  ["missing origin", [{ kind: "url" }]],
  ["unknown kind", [{ kind: "ftp", origin: "ftp://x.test" }]],
  ["cache without id", [{ kind: "doc_cache", origin: "https://x.test/a" }]],
  ["snippet without id", [{ kind: "snippet", origin: "/vault/snippet/a.md" }]],
  ["extra property", [{ kind: "url", origin: "https://x.test/a", body: "page" }]],
  ["file without assignment", [{ kind: "assignment_file", id: FILE_PATH }]],
  [
    "file with a signed URL",
    [{ kind: "assignment_file", id: "https://x.test/sign?token=t", assignment_id: "0a1b2c3d" }],
  ],
  [
    "file under another assignment",
    [{ kind: "assignment_file", id: FILE_PATH, assignment_id: "ffffffff" }],
  ],
  ["too many", Array.from({ length: 21 }, () => ({ kind: "url", origin: "https://x.test/a" }))],
])("sources reject %s", (_case, sources) => {
  assert.throws(() => sendRequest(agent, withSources(sources)));
});

import assert from "node:assert/strict";
import { describe, test } from "vitest";
import {
  commissionKey,
  fingerprint,
  isNew,
  OWNER_UPDATE_ENTRY,
  restoreLedger,
  transitionOf,
  turnHasOwnerText,
  type BranchEntry,
} from "../owner-updates.ts";
import { reference, referenceKey, type Message, type MessageContent } from "../schemas.ts";
import { completedContent, content, requestContent } from "./fixtures.ts";

const conversation = "7c9e6679-7425-40de-944b-e07fc1f90ae7";
let sequence = 0;
const message = (overrides: Partial<Message> = {}): Message => {
  sequence++;
  return {
    conversation_id: conversation,
    id: sequence.toString(16).padStart(12, "0"),
    sender: "manager",
    recipient: "cos",
    message_type: "chat",
    content: content("Status"),
    delivery: "queue",
    status: "created",
    in_reply_to: null,
    response_due: null,
    created_at: new Date(Date.UTC(2026, 0, 1, 0, sequence)).toISOString(),
    read_at: null,
    replied_at: null,
    ...overrides,
  };
};
const blocked = (blocker: string): MessageContent =>
  content("Blocked", { result: { state: "blocked", checks: [], blocker } });

describe("transitionOf", () => {
  test.each([
    ["complete", completedContent("Done"), "complete"],
    ["blocked", blocked("Missing credentials"), "blocked"],
    ["in_progress", content("Working", { result: { state: "in_progress", checks: [] } }), null],
    ["no result", content("Chat"), null],
    ["requirements only", requestContent("Approve?", ["Owner decision"]), null],
  ] as const)("manager %s to cos -> %s", (_name, body, expected) => {
    assert.equal(transitionOf(message({ content: body }), "cos"), expected);
  });

  test.each([
    ["worker-1", "cos"],
    ["cos", "cos"],
    ["manager", "manager"],
    ["manager", "worker-1"],
  ])("sender %s with role %s is not an owner transition", (sender, role) => {
    assert.equal(transitionOf(message({ sender, content: completedContent("Done") }), role), null);
  });
});

describe("fingerprint", () => {
  test("normalizes blocker case and whitespace", () => {
    assert.equal(
      fingerprint("blocked", blocked("  Missing   API\tkey ")),
      fingerprint("blocked", blocked("missing api key")),
    );
  });

  test("distinguishes different blockers", () => {
    assert.notEqual(
      fingerprint("blocked", blocked("Missing API key")),
      fingerprint("blocked", blocked("CI is red")),
    );
  });

  test("is stable for completion regardless of content", () => {
    assert.equal(
      fingerprint("complete", completedContent("A")),
      fingerprint("complete", completedContent("B", ["x", "y"])),
    );
  });
});

describe("commissionKey", () => {
  test("uses the earliest cos-to-manager message in the chain", () => {
    const origin = message({ sender: "cos", recipient: "manager" });
    const followup = message({ sender: "cos", recipient: "manager", in_reply_to: origin.id });
    const progress = message({ in_reply_to: origin.id });
    const delivered = message({
      content: completedContent("Done"),
      in_reply_to: progress.id,
    });
    assert.equal(
      commissionKey(delivered, [progress, followup, origin]),
      referenceKey(reference(origin)),
    );
  });

  test.each([
    ["an empty chain", () => []],
    ["a chain without cos requests", () => [message(), message({ sender: "worker-1" })]],
  ])("falls back to the delivered message for %s", (_name, chain) => {
    const delivered = message({ content: completedContent("Done") });
    assert.equal(commissionKey(delivered, chain()), referenceKey(reference(delivered)));
  });
});

describe("ledger", () => {
  const entry = (data: unknown, customType = OWNER_UPDATE_ENTRY, type = "custom"): BranchEntry => ({
    type,
    customType,
    data,
  });

  test("restores the last fingerprint per commission and ignores malformed entries", () => {
    const ledger = restoreLedger([
      entry({ commission: "a", fingerprint: "blocked:ci" }),
      entry({ commission: "a", fingerprint: "complete" }),
      entry({ commission: "b", fingerprint: "blocked:key" }),
      entry({ commission: "c" }),
      entry({ commission: 1, fingerprint: "complete" }),
      entry(undefined),
      entry({ commission: "d", fingerprint: "complete" }, "agent-mail-uncertain"),
      entry({ commission: "e", fingerprint: "complete" }, OWNER_UPDATE_ENTRY, "custom_message"),
    ]);
    assert.deepEqual(
      [...ledger],
      [
        ["a", "complete"],
        ["b", "blocked:key"],
      ],
    );
  });

  test.each([
    ["repeated fingerprint", "a", "complete", false],
    ["changed fingerprint", "a", "blocked:ci", true],
    ["unknown commission", "z", "complete", true],
  ])("%s is new: %s", (_name, key, fp, expected) => {
    const ledger = restoreLedger([entry({ commission: "a", fingerprint: "complete" })]);
    assert.equal(isNew(ledger, key, fp), expected);
  });
});

describe("turnHasOwnerText", () => {
  const ref = { conversation_id: conversation, id: "00000000abcd" };
  const mail = (message_ref: unknown = ref): BranchEntry => ({
    type: "custom_message",
    customType: "agent-mail",
    details: { message_ref },
  });
  const said = (text: string, role = "assistant"): BranchEntry => ({
    type: "message",
    message: { role, content: [{ type: "text", text }] },
  });
  const reply = (stopReason: string | undefined, ...content: unknown[]): BranchEntry => ({
    type: "message",
    message: { role: "assistant", content, stopReason },
  });
  const text = (value: string) => ({ type: "text", text: value });
  const toolCall = { type: "toolCall", id: "call-1", name: "bash", arguments: {} };

  test.each([
    ["no text", [mail()], false],
    ["empty text", [mail(), said("")], false],
    ["internal marker only", [mail(), said("<!-- internal -->")], false],
    ["whitespace and internal marker", [mail(), said("\n  <!-- internal -->\n ")], false],
    ["real text", [mail(), said("Manager verified the change.")], true],
    ["text before the mail entry", [said("Earlier update"), mail(), said("")], false],
    ["text in a non-assistant message", [mail(), said("Owner question", "user")], false],
    [
      "text after a different mail entry",
      [mail({ ...ref, id: "00000000ffff" }), said("Hi")],
      false,
    ],
    ["text with no matching mail entry", [said("Hi")], false],
  ] as const)("%s -> %s", (_name, entries, expected) => {
    assert.equal(turnHasOwnerText(entries, ref), expected);
  });

  // Comment handling follows pi-telegram 0.60.1 delivery: closed comments are stripped
  // everywhere, including inside fenced code blocks, and text from an unclosed "<!--" is dropped.
  test.each([
    ["any comment alone", "<!-- note to self -->", false],
    ["comment plus outside text", "<!-- internal -->\nShipped the fix.", true],
    ["text entirely inside a comment", "<!-- Shipped the fix. -->", false],
    ["text between two comments", "<!-- a --> Hi <!-- b -->", true],
    ["only whitespace between two comments", "<!-- a --> <!-- b -->", false],
    ["text before an unclosed comment", "Use <!-- to start", true],
    ["unclosed comment only", "<!-- never closed", false],
    // The comment is stripped, but the bare fence markers are still non-empty, and pi-telegram
    // sends any non-empty stripped markdown.
    ["fenced code block holding only a comment", "```\n<!-- x -->\n```", true],
    ["text before a trailing partial comment", "Done <!", true],
    ["partial comment only", "<!-", false],
    ["list marker owned by a comment line", "- <!-- internal -->", false],
  ] as const)("%s -> %s", (_name, body, expected) => {
    assert.equal(turnHasOwnerText([mail(), said(body)], ref), expected);
  });

  test.each([
    ["error", false],
    ["aborted", false],
    ["stop", true],
    ["toolUse", true],
  ] as const)("text with stopReason %s -> %s", (stopReason, expected) => {
    assert.equal(turnHasOwnerText([mail(), reply(stopReason, text("Status"))], ref), expected);
  });

  test.each([
    [
      "intermediate text then final text",
      [
        mail(),
        reply("toolUse", text("Checking the build."), toolCall),
        reply("stop", text("Build is green.")),
      ],
      true,
    ],
    [
      "intermediate text with a tool call only",
      [mail(), reply("toolUse", text("Checking the build."), toolCall)],
      true,
    ],
    [
      "internal-only intermediate and final text",
      [
        mail(),
        reply("toolUse", text("<!-- internal -->"), toolCall),
        reply("stop", text("<!-- internal -->")),
      ],
      false,
    ],
    [
      "thinking only",
      [mail(), reply("stop", { type: "thinking", thinking: "Owner should hear this." })],
      false,
    ],
    [
      "visible text in an errored message only",
      [mail(), reply("error", text("Partial reply")), reply("stop", text("<!-- internal -->"))],
      false,
    ],
  ] as const)("%s -> %s", (_name, entries, expected) => {
    assert.equal(turnHasOwnerText(entries, ref), expected);
  });
});

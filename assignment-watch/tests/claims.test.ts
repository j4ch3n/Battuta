import { expect, test, vi } from "vitest";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { CLAIM_NOTICE_PREFIX, claimNotice, orderClaimNotices } from "../claims.ts";
import watch from "../index.ts";

const realtime = vi.hoisted(() => {
  const state: {
    emit?: (event: unknown) => void;
    filter?: unknown;
    removeChannel: ReturnType<typeof vi.fn>;
    createClient: ReturnType<typeof vi.fn>;
  } = { removeChannel: vi.fn(() => Promise.resolve("ok")), createClient: vi.fn() };
  return state;
});
vi.mock("@supabase/supabase-js", () => ({
  createClient: realtime.createClient.mockImplementation(() => {
    const channel = {
      on: (_kind: string, filter: unknown, handler: (event: unknown) => void) => {
        realtime.filter = filter;
        realtime.emit = handler;
        return channel;
      },
      subscribe: () => channel,
    };
    return { channel: () => channel, removeChannel: realtime.removeChannel };
  }),
}));

const claimed = { id: "0123abcd", project: "atlas", status: "in_process", claimed_by: "worker-1" };

test.each([
  ["a new claim", { claimed_by: null }, claimed, true],
  ["a lease renewal", { claimed_by: "worker-1" }, claimed, false],
  ["the first claim step", { claimed_by: null }, { ...claimed, claimed_by: null }, false],
  ["a cancel", { claimed_by: null }, { ...claimed, status: "cancelled" }, false],
  ["a completion", { claimed_by: null }, { ...claimed, status: "done" }, false],
  ["a block", { claimed_by: null }, { ...claimed, status: "blocked" }, false],
])("claimNotice for %s", (_case, old, row, notices) => {
  const text = claimNotice({ old, new: { ...row, claimed_at: "2026-12-02T20:58:01Z" } });
  if (!notices) return expect(text).toBeUndefined();
  expect(text?.startsWith(CLAIM_NOTICE_PREFIX)).toBe(true);
  for (const part of ["0123abcd", "atlas", "worker-1"]) expect(text).toContain(part);
});

const notice = (text: string) => ({
  role: "custom" as const,
  customType: "assignment-claimed",
  content: text,
  display: true,
  timestamp: 2,
});
const mail = {
  role: "custom" as const,
  customType: "agent-mail",
  content: JSON.stringify({ sender: "cos", content: { objective: "Plan it" } }),
  display: true,
  timestamp: 1,
};
const user = {
  role: "user" as const,
  content: [{ type: "text" as const, text: "Hi" }],
  timestamp: 1,
};
const textOf = (message: object) =>
  "content" in message && typeof message.content === "string"
    ? message.content
    : ((message as { content: { text: string }[] }).content ?? [])
        .map((part) => part.text)
        .join("");

test.each([
  ["mail from cos", mail, "[Message from cos]", 2],
  ["a user message", user, "[Message from user]", 1],
])(
  "notices that arrive with %s are shown first and the message is labelled",
  (_c, start, label, count) => {
    const notices = Array.from({ length: count }, (_, i) => notice(`${CLAIM_NOTICE_PREFIX} ${i}`));
    const input = [start, ...notices];
    const before = structuredClone(input);
    const output = orderClaimNotices(input);
    expect(output.slice(0, count)).toEqual(notices);
    const labelled = output[count];
    expect(textOf(labelled).startsWith(`${label}\n`)).toBe(true);
    expect(textOf(labelled)).toContain(textOf(start));
    expect(input).toEqual(before);
  },
);

test("a message without notices is left unlabelled", () => {
  const input = [mail, user];
  expect(orderClaimNotices(input)).toEqual(input);
});

async function boot(env = true) {
  vi.unstubAllEnvs();
  if (env) {
    vi.stubEnv("SUPABASE_URL", "http://127.0.0.1:54321");
    vi.stubEnv("SUPABASE_SECRET_KEY", "local-test-key");
  } else {
    vi.stubEnv("SUPABASE_URL", "");
    vi.stubEnv("SUPABASE_SECRET_KEY", "");
  }
  const handlers = new Map<string, (event: unknown) => unknown>();
  const sendMessage = vi.fn();
  watch({
    on: (name: string, handler: (event: unknown) => unknown) => handlers.set(name, handler),
    sendMessage,
  } as unknown as ExtensionAPI);
  await handlers.get("session_start")!({ reason: "startup" });
  return { handlers, sendMessage };
}

test("Manager gets each claim notice on its next turn, ordered before the message it arrives with", async () => {
  const { handlers, sendMessage } = await boot();
  expect(realtime.filter).toEqual({ event: "UPDATE", schema: "public", table: "assignments" });
  realtime.emit!({
    old: { claimed_by: null },
    new: { ...claimed, claimed_at: "2026-12-02T20:58:01Z" },
  });
  realtime.emit!({ old: { claimed_by: "worker-1" }, new: claimed });
  expect(sendMessage).toHaveBeenCalledTimes(1);
  expect(sendMessage).toHaveBeenCalledWith(
    expect.objectContaining({ customType: "assignment-claimed" }),
    { deliverAs: "nextTurn" },
  );
  const result = handlers.get("context")!({ messages: [mail, notice(CLAIM_NOTICE_PREFIX)] }) as {
    messages: object[];
  };
  expect(textOf(result.messages[1]).startsWith("[Message from cos]")).toBe(true);
  await handlers.get("session_shutdown")!({});
  expect(realtime.removeChannel).toHaveBeenCalledTimes(1);
});

test("without Supabase settings Manager runs on without claim notices", async () => {
  realtime.createClient.mockClear();
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  const { handlers } = await boot(false);
  expect(realtime.createClient).not.toHaveBeenCalled();
  expect(log).toHaveBeenCalled();
  await handlers.get("session_shutdown")!({});
  log.mockRestore();
});

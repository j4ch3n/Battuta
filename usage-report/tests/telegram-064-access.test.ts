import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// WHITE-BOX TEST SEAM. This suite imports the compiled, unexported files of the pinned
// @llblab/pi-telegram package (dist/lib/updates.js and dist/lib/config.js). Those files are
// private implementation, not upstream public API: the package's "exports" map does not expose
// the access planner. The suite runs the real 0.64.0 access logic on synthetic updates and
// config only. It performs no network, transport, token, file or live-bridge access.
// The version guard below must be updated together with the pin on any upgrade; a changed
// package fails here rather than silently testing different logic.
const PKG = new URL("../node_modules/@llblab/pi-telegram/", import.meta.url);
const PINNED_VERSION = "0.64.0";
const installedVersion = (
  JSON.parse(readFileSync(new URL("package.json", PKG), "utf8")) as { version: string }
).version;

type Plan = { kind: string; shouldDeny?: boolean };
type Planner = {
  buildTelegramUpdateExecutionPlanFromUpdate: (
    update: object,
    allowedUserId: number,
    access: object,
  ) => Plan;
};
type Config = { normalizeTelegramProfileAccessConfig: (raw: unknown) => object | undefined };

const { buildTelegramUpdateExecutionPlanFromUpdate } = (await import(
  new URL("dist/lib/updates.js", PKG).href
)) as Planner;
const { normalizeTelegramProfileAccessConfig } = (await import(
  new URL("dist/lib/config.js", PKG).href
)) as Config;

const OWNER = 1001;
const OTHER = 2002;
const GUEST = 3003;
const GROUP = -4004;

// The runtime passes {} (not undefined) when a profile has no access block.
const access = (raw?: unknown): object => normalizeTelegramProfileAccessConfig(raw) ?? {};

const privateChat = (id: number) => ({ id, type: "private" });
const groupChat = { id: GROUP, type: "supergroup", title: "synthetic" };
const user = (id: number) => ({ id, is_bot: false, first_name: "synthetic" });
const message = (chat: object, from: number) => ({
  update_id: 1,
  message: { message_id: 1, date: 1, chat, from: user(from), text: "hi" },
});
const guestMessage = (from: number) => ({
  update_id: 2,
  guest_message: { message_id: 1, date: 1, chat: privateChat(5005), from: user(from), text: "hi" },
});

// Collapses the planner's plan into the outcome the bridge acts on.
function outcome(plan: Plan): string {
  if (plan.kind === "ignore") return "ignored";
  if (plan.kind === "guest") return plan.shouldDeny ? "guest-denied" : "guest-allowed";
  return plan.shouldDeny ? "denied" : "allowed";
}

describe("pi-telegram 0.64.0 installed package seam", () => {
  it("is the pinned version, so the private-file coupling still matches", () => {
    expect(installedVersion).toBe(PINNED_VERSION);
  });
});

describe("pi-telegram 0.64.0 sender access (real planner, synthetic inputs)", () => {
  it.each([
    // Owner private is allowed, with and without an access block.
    ["owner private, no access block", "allowed", message(privateChat(OWNER), OWNER), undefined],
    [
      "owner private, with access block",
      "allowed",
      message(privateChat(OWNER), OWNER),
      { allowUsers: [{ userId: GUEST }] },
    ],
    // Unauthorized private is denied. Private is owner-only, so an allowlisted user is still denied.
    ["other private, no access block", "denied", message(privateChat(OTHER), OTHER), undefined],
    [
      "other private, allowlisted in access",
      "denied",
      message(privateChat(OTHER), OTHER),
      { allowUsers: [{ userId: OTHER }] },
    ],
    // Group access is off by default and silent for non-owners.
    ["other in group, no access block", "ignored", message(groupChat, OTHER), undefined],
    [
      "allowlisted in group, group not configured",
      "ignored",
      message(groupChat, GUEST),
      { allowUsers: [{ userId: GUEST }] },
    ],
    [
      "allowlisted in group, group disabled",
      "ignored",
      message(groupChat, GUEST),
      { groups: [{ chatId: GROUP, enabled: false }], allowUsers: [{ userId: GUEST }] },
    ],
    [
      "allowlisted in group, group enabled",
      "allowed",
      message(groupChat, GUEST),
      { groups: [{ chatId: GROUP, enabled: true }], allowUsers: [{ userId: GUEST }] },
    ],
    [
      "other in group, group enabled all-except-denied",
      "allowed",
      message(groupChat, OTHER),
      { groups: [{ chatId: GROUP, enabled: true, members: "all-except-denied" }] },
    ],
    [
      "denied user in enabled all-except-denied group",
      "ignored",
      message(groupChat, GUEST),
      {
        groups: [{ chatId: GROUP, enabled: true, members: "all-except-denied" }],
        denyUsers: [{ userId: GUEST }],
      },
    ],
    ["owner in group, no access block", "allowed", message(groupChat, OWNER), undefined],
    // Guest is denied unless explicitly allowlisted with a non-groups scope.
    ["guest, no access block", "guest-denied", guestMessage(GUEST), undefined],
    [
      "guest, scope groups only",
      "guest-denied",
      guestMessage(GUEST),
      { allowUsers: [{ userId: GUEST, scope: "groups" }] },
    ],
    [
      "guest, allowlisted scope guest",
      "guest-allowed",
      guestMessage(GUEST),
      { allowUsers: [{ userId: GUEST, scope: "guest" }] },
    ],
    [
      "guest, allowlisted default scope",
      "guest-allowed",
      guestMessage(GUEST),
      { allowUsers: [{ userId: GUEST }] },
    ],
    [
      "guest, denyUsers overrides allowlist",
      "guest-denied",
      guestMessage(GUEST),
      { allowUsers: [{ userId: GUEST }], denyUsers: [{ userId: GUEST }] },
    ],
  ])("%s -> %s", (_name, expected, update, raw) => {
    const plan = buildTelegramUpdateExecutionPlanFromUpdate(update, OWNER, access(raw));
    expect(outcome(plan)).toBe(expected);
  });
});

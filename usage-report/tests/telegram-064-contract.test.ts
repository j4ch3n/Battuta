import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";

const telegram = vi.hoisted(() => ({ register: vi.fn(() => vi.fn()) }));

vi.mock("@llblab/pi-telegram/commands", () => ({ registerTelegramCommand: telegram.register }));
vi.mock("@llblab/pi-telegram/delivery", () => ({ sendTelegramView: vi.fn() }));

const { default: usageReport } = await import("../index.ts");

// Copied from @llblab/pi-telegram 0.64.0 lib/commands.ts BUILTIN_COMMANDS (TELEGRAM_RESERVED_COMMAND_NAMES).
const RESERVED_COMMAND_NAMES = [
  "stop", "name", "new", "quit", "abort", "next", "continue", "status", "queue", "compact",
  "model", "thinking", "settings", "allow", "revoke", "block", "unblock", "group", "help", "start",
];

const installed = (file: string) =>
  readFileSync(new URL(`../node_modules/@llblab/pi-telegram/${file}`, import.meta.url), "utf8");

describe("pi-telegram 0.64.0 companion command contract", () => {
  it("registers /usage under a name the bridge does not reserve", () => {
    const events = new Map<string, () => void>();
    usageReport({ on: (name: string, listener: () => void) => events.set(name, listener) } as never);
    events.get("session_start")?.();
    expect(telegram.register).toHaveBeenCalledWith(expect.objectContaining({ name: "usage" }));
    expect(RESERVED_COMMAND_NAMES).not.toContain("usage");
  });

  it("keeps the copied reserved list equal to the installed package's built-ins", () => {
    const names = [...installed("lib/commands.ts").matchAll(/^ {2}builtin\("([a-z]+)"/gm)].map((m) => m[1]);
    expect([...names].sort()).toEqual([...RESERVED_COMMAND_NAMES].sort());
  });
});

describe("pi-telegram 0.64.0 IPC protocol", () => {
  it("requires protocol version 4 in the installed package", () => {
    // Upstream lib/bus.ts rejects v3 peers, so every instance sharing the bot upgrades together.
    expect(installed("lib/bus.ts")).toMatch(/TELEGRAM_BUS_PROTOCOL_VERSION = 4 as const/);
  });

  it("is documented as a coordinated cutover", () => {
    const doc = readFileSync(new URL("../../docs/telegram-064-migration.md", import.meta.url), "utf8");
    expect(doc).toMatch(/IPC v4/);
    expect(doc).toMatch(/Stop every Pi instance/);
  });
});

describe("pi-telegram 0.64.0 access decision", () => {
  // Documented gap: evaluateTelegramSenderAccess (lib/config.ts) is not reachable through the
  // package "exports" map (only ".", inbound, outbound, delivery, activity, updates, commands,
  // sections, status, voice, keyboard). The logic is deliberately not copied here.
  it.todo("owner private -> allow; non-owner private -> deny owner-only (needs an exported decision function)");
  it.todo("non-owner guest without access -> deny; non-owner in group without groups config -> silent deny; owner in group -> allow");
});

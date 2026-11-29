import { beforeEach, describe, expect, it, vi } from "vitest";

const telegram = vi.hoisted(() => ({
  register: vi.fn(),
  unregister: vi.fn(),
  send: vi.fn(),
  summary: vi.fn(),
}));

vi.mock("@llblab/pi-telegram/commands", () => ({ registerTelegramCommand: telegram.register }));
vi.mock("@llblab/pi-telegram/delivery", () => ({ sendTelegramView: telegram.send }));
vi.mock("../usage.ts", () => ({ runCli: vi.fn(), usageSummary: telegram.summary }));

const { default: usageReport } = await import("../index.ts");

type Handler = (ctx: { reply: (text: string) => Promise<void> }) => Promise<void>;

function start() {
  const events = new Map<string, () => void>();
  usageReport({ on: (name: string, listener: () => void) => events.set(name, listener) } as never);
  return (name: string) => events.get(name)?.();
}

function handler(): Handler {
  return (telegram.register.mock.lastCall?.[0] as { handler: Handler }).handler;
}

describe("usage extension", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    telegram.register.mockReturnValue(telegram.unregister);
    telegram.summary.mockResolvedValue("📊 **Usage**");
  });

  it("registers /usage in the Telegram menu when a session starts", () => {
    start()("session_start");
    expect(telegram.register).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "usage",
        showInMenu: true,
        emoji: expect.any(String) as string,
        description: expect.any(String) as string,
      }),
    );
  });

  it("sends the summary as rendered Markdown to this instance's chat", async () => {
    telegram.send.mockResolvedValue({ ok: true, value: {} });
    start()("session_start");
    const reply = vi.fn();
    await handler()({ reply });
    expect(telegram.send).toHaveBeenCalledWith(
      { text: "📊 **Usage**", parseMode: "markdown" },
      { scope: { kind: "instance" } },
    );
    expect(reply).not.toHaveBeenCalled();
  });

  it("replies with the delivery failure when the summary cannot be sent", async () => {
    telegram.send.mockResolvedValue({
      ok: false,
      reason: "target-unavailable",
      message: "No Telegram target.",
    });
    start()("session_start");
    const reply = vi.fn();
    await handler()({ reply });
    expect(reply).toHaveBeenCalledWith("Usage summary could not be delivered: No Telegram target.");
  });

  it("replaces the registration on a new session and removes it at shutdown", () => {
    const emit = start();
    emit("session_start");
    emit("session_start");
    expect(telegram.unregister).toHaveBeenCalledTimes(1);
    emit("session_shutdown");
    expect(telegram.unregister).toHaveBeenCalledTimes(2);
    emit("session_shutdown");
    expect(telegram.unregister).toHaveBeenCalledTimes(2);
  });
});

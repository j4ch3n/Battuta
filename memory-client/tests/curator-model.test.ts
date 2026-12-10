import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import { expect, test, vi } from "vitest";
import { modelCurator } from "../curator-model.ts";

function host() {
  const complete = vi.fn().mockResolvedValue({
    stopReason: "stop",
    content: [{ type: "text", text: '{"items":[]}' }],
  });
  return {
    model: { id: "current-model", provider: "test" } as ExtensionContext["model"],
    modelRegistry: { complete },
  };
}

test("uses the current model with an isolated request and cancellation signal", async () => {
  const ctx = host();
  const runner = modelCurator(ctx);
  const signal = new AbortController().signal;
  expect(await runner('{"query":"hello"}', signal)).toBe('{"items":[]}');
  const [model, context, options] = ctx.modelRegistry.complete.mock.calls[0] as [
    unknown,
    { messages: { role: string; content: string; timestamp: number }[]; tools?: unknown },
    { signal: AbortSignal },
  ];
  expect(model).toBe(ctx.model);
  expect(context.messages).toHaveLength(1);
  expect(context.messages[0]).toMatchObject({ role: "user", content: '{"query":"hello"}' });
  expect(context.messages[0].timestamp).toEqual(expect.any(Number));
  expect(context.tools).toBeUndefined();
  expect(options.signal).toBe(signal);
  ctx.model = { id: "switched-model", provider: "test" } as ExtensionContext["model"];
  await runner("{}", signal);
  expect(ctx.modelRegistry.complete.mock.calls[1][0]).toBe(ctx.model);
});

test("rejects a missing model without invoking a provider", async () => {
  const ctx = host();
  ctx.model = undefined;
  await expect(modelCurator(ctx)("{}", new AbortController().signal)).rejects.toThrow();
  expect(ctx.modelRegistry.complete).not.toHaveBeenCalled();
});

test.each(["error", "aborted"])(
  "rejects a %s reply without exposing its text",
  async (stopReason) => {
    const ctx = host();
    ctx.modelRegistry.complete.mockResolvedValue({
      stopReason,
      content: [{ type: "text", text: "private provider details" }],
    });
    await expect(modelCurator(ctx)("{}", new AbortController().signal)).rejects.toThrow(
      /^model unavailable$/,
    );
  },
);

test("rejects oversized output and already-cancelled requests", async () => {
  const ctx = host();
  ctx.modelRegistry.complete.mockResolvedValue({
    stopReason: "stop",
    content: [{ type: "text", text: "x".repeat(32_001) }],
  });
  await expect(modelCurator(ctx)("{}", new AbortController().signal)).rejects.toThrow();
  ctx.modelRegistry.complete.mockClear();
  await expect(modelCurator(ctx)("{}", AbortSignal.abort())).rejects.toMatchObject({
    name: "AbortError",
  });
  expect(ctx.modelRegistry.complete).not.toHaveBeenCalled();
});

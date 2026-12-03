import { describe, expect, test, vi } from "vitest";
import type { InferenceRequest } from "../cos-stance-infer.ts";
import {
  INFERENCE_TIMEOUT_MS,
  MAX_INFERENCE_CHARS,
  MAX_INFERENCE_LINES,
  capLines,
  modelInfer,
  parseObservations,
} from "../cos-stance-model.ts";

const request: InferenceRequest = {
  lines: [{ conversation: "abc123def456", day: "2026-11-25", speaker: "cos", text: "Done." }],
  existing: [{ id: "s-001", statement: "Lead with the answer.", reason: "Faster to read." }],
};
const observation = { statement: "Keep replies short.", kind: "conduct" };

/** A registry whose `complete` returns one assistant message with the given text and stop reason. */
function host(text: string, stopReason = "stop", model: object | null = { id: "m" }) {
  const complete = vi.fn(() => Promise.resolve({ stopReason, content: [{ type: "text", text }] }));
  return {
    complete,
    host: { model: model ?? undefined, modelRegistry: { complete } } as never,
  };
}

describe("model-backed inference", () => {
  test("sends the safe lines and existing items to the session model and parses the array", async () => {
    const { complete, host: fake } = host(JSON.stringify([observation]));
    const signal = new AbortController().signal;
    const result = await modelInfer(fake, signal)(request);
    expect(result).toEqual([observation]);
    expect(complete).toHaveBeenCalledTimes(1);
    const [model, context, options] = complete.mock.calls[0] as unknown as [
      unknown,
      { messages: { role: string; content: string }[] },
      { signal: AbortSignal },
    ];
    expect(model).toEqual({ id: "m" });
    expect(JSON.parse(context.messages[0].content)).toEqual(request);
    expect(options.signal).toBe(signal);
  });

  test("accepts a reply wrapped in a code fence", async () => {
    const reply = "```json\n" + JSON.stringify([observation]) + "\n```";
    expect(await modelInfer(host(reply).host)(request)).toEqual([observation]);
  });

  test.each([
    ["no model is selected", host("[]", "stop", null).host, /no model/],
    ["the request fails", host("[]", "error").host, /request error/],
    ["the request is aborted", host("[]", "aborted").host, /request aborted/],
    ["the reply is not JSON", host("Sure, here you go").host, /not JSON/],
    ["the reply is JSON but not an array", host('{"a":1}').host, /not a JSON array/],
  ])("fails when %s", async (_name, fake, message) => {
    await expect(modelInfer(fake)(request)).rejects.toThrow(message);
  });

  test("an error never carries the model's reply text", async () => {
    const secret = "private conversation text";
    await expect(modelInfer(host(secret).host)(request)).rejects.not.toThrow(secret);
    expect(() => parseObservations(secret)).toThrow(/^(?!.*private)/);
  });

  test("keeps only the newest lines within the line and character caps", async () => {
    const line = (n: number, text = "x") => ({ ...request.lines[0], day: `d${n}`, text });
    const many = Array.from({ length: MAX_INFERENCE_LINES + 5 }, (_, n) => line(n));
    const byCount = capLines(many);
    expect(byCount).toHaveLength(MAX_INFERENCE_LINES);
    expect(byCount.at(-1)).toBe(many.at(-1));
    expect(byCount[0]).toBe(many[5]);
    const big = Array.from({ length: 5 }, (_, n) => line(n, "y".repeat(MAX_INFERENCE_CHARS / 2)));
    expect(capLines(big)).toEqual([big[4]]);
    const { complete, host: fake } = host("[]");
    await modelInfer(fake)({ ...request, lines: many });
    const [, context] = complete.mock.calls[0] as unknown as [
      unknown,
      { messages: { content: string }[] },
    ];
    const sent = JSON.parse(context.messages[0].content) as {
      lines: unknown[];
      existing: unknown;
    };
    expect(sent.lines).toHaveLength(MAX_INFERENCE_LINES);
    expect(sent.existing).toEqual(request.existing);
  });

  test("applies a timeout signal when none is passed", async () => {
    const timeout = vi.spyOn(AbortSignal, "timeout");
    const { complete, host: fake } = host("[]");
    await modelInfer(fake)(request);
    expect(timeout).toHaveBeenCalledWith(INFERENCE_TIMEOUT_MS);
    const options = (complete.mock.calls[0] as unknown[])[2] as { signal: AbortSignal };
    expect(options.signal).toBeInstanceOf(AbortSignal);
    timeout.mockRestore();
  });
});

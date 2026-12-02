import { afterEach, describe, expect, test, vi } from "vitest";
import {
  createPermissionGate,
  UNANSWERED_DENIAL,
  UNANSWERED_LIMIT_MS,
} from "../permission-gate.ts";
import type { ProxyMessage } from "../delegate-channel.ts";

afterEach(() => {
  vi.useRealTimers();
});

const opts = (extra: Partial<{ signal: AbortSignal; blockedPath: string }> = {}) => ({
  signal: new AbortController().signal,
  ...extra,
});

describe("createPermissionGate", () => {
  function gate(readonly: boolean, timeoutMs?: number) {
    const forwarded: ProxyMessage[] = [];
    const onPendingChange = vi.fn();
    const permissions = createPermissionGate({
      denied: (tool) => (readonly && tool === "Write" ? "this run is read-only" : undefined),
      forward: (message) => forwarded.push(message),
      timeoutMs,
      onPendingChange,
    });
    return { permissions, forwarded, onPendingChange };
  }

  test("a tool the run forbids is denied without asking the worker", async () => {
    const { permissions, forwarded } = gate(true);
    const result = await permissions.canUseTool("Write", {}, opts());
    expect(result.behavior).toBe("deny");
    expect(forwarded).toEqual([]);
  });

  test("AskUserQuestion is forwarded as a question", () => {
    const { permissions, forwarded } = gate(true);
    const questions = [{ question: "Pick a colour", options: [] }];
    void permissions.canUseTool("AskUserQuestion", { questions }, opts());
    expect(forwarded).toEqual([
      { type: "request", id: expect.any(String) as string, kind: "question", questions },
    ]);
  });

  test("another tool is forwarded as a permission request with its blocked path", () => {
    const { permissions, forwarded } = gate(false);
    void permissions.canUseTool(
      "Bash",
      { command: "npm install" },
      opts({ blockedPath: "/opt/lib" }),
    );
    expect(forwarded).toEqual([
      {
        type: "request",
        id: expect.any(String) as string,
        kind: "permission",
        tool: "Bash",
        input: { command: "npm install" },
        path: "/opt/lib",
      },
    ]);
  });

  test("an allowing answer allows the tool call", async () => {
    const { permissions, forwarded } = gate(false);
    const pending = permissions.canUseTool("Bash", { command: "ls" }, opts());
    const { id } = forwarded[0] as { id: string };
    permissions.answer({ type: "answer", id, allow: true, text: "" });
    expect(await pending).toMatchObject({ behavior: "allow", updatedInput: { command: "ls" } });
  });

  test("a refusing answer denies with the worker's text", async () => {
    const { permissions, forwarded } = gate(false);
    const pending = permissions.canUseTool("Bash", { command: "rm -rf x" }, opts());
    const { id } = forwarded[0] as { id: string };
    permissions.answer({ type: "answer", id, allow: false, text: "outside the commission" });
    expect(await pending).toEqual({ behavior: "deny", message: "outside the commission" });
  });

  test("an answer to AskUserQuestion puts the text into updatedInput.answers", async () => {
    const { permissions, forwarded } = gate(false);
    const questions = [{ question: "Pick a colour", options: [] }];
    const pending = permissions.canUseTool("AskUserQuestion", { questions }, opts());
    const { id } = forwarded[0] as { id: string };
    permissions.answer({ type: "answer", id, allow: true, text: "blue" });
    expect(await pending).toEqual({
      behavior: "allow",
      updatedInput: { questions, answers: { "Pick a colour": "blue" } },
    });
  });

  test("an unanswered request is denied with the fixed text after timeoutMs and forwards expired", async () => {
    vi.useFakeTimers();
    const { permissions, forwarded } = gate(false, 1000);
    const pending = permissions.canUseTool("Bash", { command: "ls" }, opts());
    const { id } = forwarded[0] as { id: string };
    await vi.advanceTimersByTimeAsync(1000);
    expect(await pending).toEqual({ behavior: "deny", message: UNANSWERED_DENIAL });
    expect(forwarded[1]).toEqual({ type: "expired", id });
  });

  test("without timeoutMs a request is denied once UNANSWERED_LIMIT_MS passes", async () => {
    vi.useFakeTimers();
    const { permissions } = gate(false);
    const pending = permissions.canUseTool("Bash", { command: "ls" }, opts());
    await vi.advanceTimersByTimeAsync(UNANSWERED_LIMIT_MS - 1);
    expect(permissions.pending).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    expect((await pending).behavior).toBe("deny");
  });

  test("an answer arriving after expiry is ignored", async () => {
    vi.useFakeTimers();
    const { permissions, forwarded, onPendingChange } = gate(false, 1000);
    const pending = permissions.canUseTool("Bash", { command: "ls" }, opts());
    const { id } = forwarded[0] as { id: string };
    await vi.advanceTimersByTimeAsync(1000);
    permissions.answer({ type: "answer", id, allow: true, text: "" });
    expect((await pending).behavior).toBe("deny");
    expect(onPendingChange.mock.calls).toEqual([[1], [0]]);
  });

  test("stop settles pending requests", async () => {
    const { permissions } = gate(false);
    const first = permissions.canUseTool("Bash", { command: "a" }, opts());
    const second = permissions.canUseTool("Bash", { command: "b" }, opts());
    permissions.denyAll("stopped by the worker");
    expect(await first).toEqual({ behavior: "deny", message: "stopped by the worker" });
    expect(await second).toEqual({ behavior: "deny", message: "stopped by the worker" });
    expect(permissions.pending).toBe(0);
  });

  test("an aborted request settles as denied", async () => {
    const { permissions } = gate(false);
    const controller = new AbortController();
    const pending = permissions.canUseTool(
      "Bash",
      { command: "a" },
      opts({ signal: controller.signal }),
    );
    controller.abort();
    expect((await pending).behavior).toBe("deny");
    expect(permissions.pending).toBe(0);
  });

  test("without forward every request is denied immediately", async () => {
    const permissions = createPermissionGate({ denied: () => undefined, onPendingChange: vi.fn() });
    const result = await permissions.canUseTool("AskUserQuestion", { questions: [] }, opts());
    expect(result.behavior).toBe("deny");
  });

  test("onPendingChange tracks the count", () => {
    const { permissions, forwarded, onPendingChange } = gate(false);
    void permissions.canUseTool("Bash", { command: "a" }, opts());
    const { id } = forwarded[0] as { id: string };
    permissions.answer({ type: "answer", id, allow: true, text: "" });
    expect(onPendingChange.mock.calls).toEqual([[1], [0]]);
  });
});

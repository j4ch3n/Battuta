import { randomUUID } from "node:crypto";
import type { ProxyMessage, WorkerMessage } from "./delegate-channel.ts";

export type PermissionResult =
  | { behavior: "allow"; updatedInput: Record<string, unknown> }
  | { behavior: "deny"; message: string };

export const UNANSWERED_DENIAL =
  "no answer; continue with your best judgment and list it under open questions";

/** How long a request may wait for the worker before it is denied, for every harness. */
export const UNANSWERED_LIMIT_MS = 180_000;

export interface PermissionGate {
  canUseTool: (
    tool: string,
    input: Record<string, unknown>,
    context: { signal: AbortSignal; blockedPath?: string },
  ) => Promise<PermissionResult>;
  answer(message: Extract<WorkerMessage, { type: "answer" }>): void;
  /** Deny every pending request (stop, socket loss). */
  denyAll(message: string): void;
  readonly pending: number;
}

/**
 * Decides a harness's permission requests and questions: tools `denied` names never run, everything else goes to the
 * worker and waits for its answer, up to a time limit after which it is denied. Without a worker (`forward`
 * undefined) every request is denied at once, as `claude -p` does.
 */
export function createPermissionGate(options: {
  /** A denial message for a tool that must never run, else undefined. */
  denied(tool: string): string | undefined;
  forward?: (message: Extract<ProxyMessage, { type: "request" | "expired" }>) => void;
  timeoutMs?: number;
  onPendingChange(count: number): void;
}): PermissionGate {
  const waiting = new Map<
    string,
    { settle(result: PermissionResult): void; tool: string; input: Record<string, unknown> }
  >();
  const settle = (id: string, result: PermissionResult) => {
    const request = waiting.get(id);
    if (!request) return;
    waiting.delete(id);
    request.settle(result);
    options.onPendingChange(waiting.size);
  };

  const canUseTool: PermissionGate["canUseTool"] = async (tool, input, { signal, blockedPath }) => {
    const message = options.denied(tool);
    if (message) return { behavior: "deny", message };
    const forward = options.forward;
    if (!forward)
      return { behavior: "deny", message: "no worker is supervising this run to approve it" };
    const id = randomUUID();
    return new Promise<PermissionResult>((resolve) => {
      const timer = setTimeout(() => {
        settle(id, { behavior: "deny", message: UNANSWERED_DENIAL });
        forward({ type: "expired", id });
      }, options.timeoutMs ?? UNANSWERED_LIMIT_MS);
      const onAbort = () => settle(id, { behavior: "deny", message: "request cancelled" });
      waiting.set(id, {
        tool,
        input,
        settle(result) {
          clearTimeout(timer);
          signal.removeEventListener("abort", onAbort);
          resolve(result);
        },
      });
      signal.addEventListener("abort", onAbort, { once: true });
      options.onPendingChange(waiting.size);
      forward(
        tool === "AskUserQuestion"
          ? { type: "request", id, kind: "question", questions: input.questions }
          : {
              type: "request",
              id,
              kind: "permission",
              tool,
              input,
              ...(blockedPath ? { path: blockedPath } : {}),
            },
      );
    });
  };

  return {
    canUseTool,
    answer({ id, allow, text }) {
      const request = waiting.get(id);
      if (!request) return;
      if (!allow) return settle(id, { behavior: "deny", message: text || "denied by the worker" });
      if (request.tool !== "AskUserQuestion")
        return settle(id, { behavior: "allow", updatedInput: request.input });
      // One answer covers every question asked; the model reads it back in the tool result.
      const questions = Array.isArray(request.input.questions) ? request.input.questions : [];
      const answers = Object.fromEntries(
        questions.map((question: { question?: unknown }) => [String(question.question), text]),
      );
      settle(id, { behavior: "allow", updatedInput: { ...request.input, answers } });
    },
    denyAll(message) {
      for (const id of [...waiting.keys()]) settle(id, { behavior: "deny", message });
    },
    get pending() {
      return waiting.size;
    },
  };
}

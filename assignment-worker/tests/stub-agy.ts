// A test-only stand-in for `agy acp`: it speaks ACP JSON-RPC over stdio, appends every message it receives to
// STUB_AGY_LOG, and plays fixed responses. STUB_AGY_FAIL names a set_config_option configId it rejects;
// STUB_AGY_EXIT makes it exit at once with an error; STUB_AGY_PERMISSION is a toolCall kind it asks permission
// for during the prompt, after which it says which option it was given.
import { appendFileSync } from "node:fs";
import { createInterface } from "node:readline";

const { STUB_AGY_LOG: log, STUB_AGY_FAIL: fail, STUB_AGY_EXIT, STUB_AGY_PERMISSION } = process.env;
if (process.argv[2] === "--version") {
  process.stdout.write("agy 0.0.0-stub\n");
  process.exit(0);
}
if (STUB_AGY_EXIT && STUB_AGY_EXIT !== "0-on-start") {
  process.stderr.write("agy: not signed in\n");
  process.exit(3);
}

type Message = { id?: number | string; method?: string; params?: Record<string, unknown> };
const send = (message: object) =>
  process.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
const update = (sessionId: unknown, text: string) =>
  send({
    method: "session/update",
    params: {
      sessionId,
      update: { sessionUpdate: "agent_message_chunk", content: { type: "text", text } },
    },
  });

let prompt: Message | undefined;
let permissionAnswer: ((optionId: unknown) => void) | undefined;
const endTurn = (stopReason: string) => {
  if (!prompt) return;
  send({
    id: prompt.id,
    result: { stopReason, usage: { inputTokens: 10, outputTokens: 5, totalTokens: 15 } },
  });
  prompt = undefined;
};

createInterface({ input: process.stdin }).on("line", (line) => {
  const message = JSON.parse(line) as Message & { result?: { outcome?: { optionId?: unknown } } };
  if (log) appendFileSync(log, `${line}\n`);
  const { id, method, params = {} } = message;
  if (method === undefined) return permissionAnswer?.(message.result?.outcome?.optionId);
  if (method === "initialize") send({ id, result: { protocolVersion: 1, agentCapabilities: {} } });
  else if (method === "session/new" || method === "session/load") {
    if (STUB_AGY_EXIT === "0-on-start") process.exit(0);
    send({
      id,
      result: {
        ...(method === "session/new" ? { sessionId: "agy-s-1" } : {}),
        modes: {
          currentModeId: "default",
          availableModes: ["default", "accept-edits", "auto", "plan"].map((m) => ({ id: m })),
        },
      },
    });
  } else if (method === "session/set_mode") send({ id, result: {} });
  else if (method === "session/set_config_option")
    send(
      params.configId === fail
        ? {
            id,
            error: {
              code: -32602,
              message: `unknown ${String(params.configId)}: ${String(params.value)}`,
            },
          }
        : { id, result: {} },
    );
  else if (method === "session/cancel") endTurn("cancelled");
  else if (method === "session/prompt") {
    prompt = message;
    if (!STUB_AGY_PERMISSION) {
      update(params.sessionId, "stub review: no findings");
      return endTurn("end_turn");
    }
    permissionAnswer = (optionId) => {
      update(params.sessionId, `chose ${String(optionId)}`);
      endTurn("end_turn");
    };
    send({
      id: "agy-perm-1",
      method: "session/request_permission",
      params: {
        sessionId: params.sessionId,
        toolCall: {
          toolCallId: "call-1",
          name: "run_command",
          kind: STUB_AGY_PERMISSION,
          args: { command: "ls" },
        },
        options: [
          { optionId: "opt-allow-always", kind: "allow_always", name: "Always" },
          { optionId: "opt-allow", kind: "allow_once", name: "Allow" },
          { optionId: "opt-reject", kind: "reject_once", name: "Reject" },
        ],
      },
    });
  }
});

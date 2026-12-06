import { spawn, type ChildProcess } from "node:child_process";
import { readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import {
  connectChannel,
  delegateDirs,
  delegateEffort,
  type ChannelClient,
} from "./delegate-channel.ts";
import { createPermissionGate } from "./permission-gate.ts";

/** ACP tool kinds a read-only (`plan`) run may never use, whatever the worker answers. */
export const READONLY_DENIED_KINDS = ["edit", "delete", "move"];

/** Parses exactly the arguments the agy harness's `buildArgs` emits; throws on anything else. */
export function parseAgyArgs(argv: string[]): { model: string; addDirs: string[] } {
  const unsupported = (arg: string | undefined): never => {
    throw new Error(`unsupported agy argument: ${arg ?? "(missing value)"}`);
  };
  let model: string | undefined;
  const addDirs: string[] = [];
  if (argv[0] !== "acp") unsupported(argv[0]);
  for (let index = 1; index < argv.length; index++) {
    const arg = argv[index];
    const value = () => argv[++index] ?? unsupported(undefined);
    if (arg === "--model") model = value();
    else if (arg === "--add-dir") addDirs.push(value());
    else unsupported(arg);
  }
  if (model === undefined) throw new Error("the agy proxy needs --model <id>");
  return { model, addDirs };
}

/** An ACP `mcpServers` entry for an HTTP server. */
export type AcpMcpServer = { type: "http"; name: string; url: string; headers: [] };

/**
 * The worker's delegated-run servers, from `harness-mcp.json` that setup writes into its `PI_CODING_AGENT_DIR`.
 * No file means no servers; a file that does not match the shape throws, so the run does not start without it.
 */
export function readHarnessConfig(
  env: NodeJS.ProcessEnv,
): { name: string; url: string; timeout?: number }[] {
  if (!env.PI_CODING_AGENT_DIR) return [];
  let text: string;
  try {
    text = readFileSync(join(env.PI_CODING_AGENT_DIR, "harness-mcp.json"), "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
    throw error;
  }
  const data: unknown = JSON.parse(text);
  const servers = isRecord(data) && Array.isArray(data.servers) ? data.servers : undefined;
  if (
    !servers ||
    !servers.every(
      (server) =>
        isRecord(server) &&
        typeof server.name === "string" &&
        typeof server.url === "string" &&
        (server.timeout === undefined ||
          (Number.isSafeInteger(server.timeout) && (server.timeout as number) > 0)),
    )
  )
    throw new Error('harness-mcp.json must be {"servers": [{"name": string, "url": string}]}');
  return servers as { name: string; url: string; timeout?: number }[];
}

export function harnessServers(env: NodeJS.ProcessEnv): AcpMcpServer[] {
  return readHarnessConfig(env).map(({ name, url }) => ({
    type: "http",
    name,
    url,
    headers: [],
  }));
}

type Message = {
  id?: unknown;
  method?: string;
  params?: Record<string, unknown>;
  result?: Record<string, unknown>;
  error?: { message?: string };
};
type Option = { optionId?: unknown; kind?: unknown };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parse(line: string): Message | undefined {
  try {
    const value: unknown = JSON.parse(line);
    return isRecord(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

/** The first option whose kind starts with `preferred`, else with `fallback`. */
function pick(options: Option[], preferred: string, fallback: string): Option | undefined {
  const starts = (prefix: string) =>
    options.find(
      (option) =>
        typeof option.optionId === "string" &&
        typeof option.kind === "string" &&
        option.kind.startsWith(prefix),
    );
  return starts(preferred) ?? starts(fallback);
}

/**
 * Runs one delegated `agy acp` session between pi-harness-delegate's ACP runner (on stdin and stdout) and agy.
 * Lines pass through unchanged, except that the proxy sets the run's model and effort on the session, answers
 * agy's permission requests through the supervising worker, and carries the worker's stop and guidance to agy.
 * Returns the exit code.
 */
export async function runAgyProxy(options: {
  argv: string[];
  env: NodeJS.ProcessEnv;
  spawnAgy(args: string[]): ChildProcess;
  stdin: NodeJS.ReadableStream;
  write(line: string): void;
  error(line: string): void;
  /** How long a permission request waits for the worker; the gate's limit when omitted. */
  timeoutMs?: number;
}): Promise<number> {
  let channel: ChannelClient | undefined;
  try {
    const args = parseAgyArgs(options.argv);
    const mcpServers = harnessServers(options.env);
    const dirs = delegateDirs(options.env);
    const effort = delegateEffort(options.env);
    const { BATTUTA_DELEGATE_SOCKET: socket, BATTUTA_DELEGATE_TOKEN: token } = options.env;
    if (socket && token) channel = await connectChannel(socket, token);
    const agy = options.spawnAgy([
      "acp",
      ...[...args.addDirs, ...dirs].flatMap((dir) => ["--add-dir", dir]),
    ]);
    return await relay(agy, channel, { ...options, model: args.model, effort, mcpServers });
  } catch (error) {
    options.error(error instanceof Error ? error.message : String(error));
    return 1;
  } finally {
    channel?.close();
  }
}

function relay(
  agy: ChildProcess,
  channel: ChannelClient | undefined,
  options: Parameters<typeof runAgyProxy>[0] & {
    model: string;
    effort: string;
    mcpServers: AcpMcpServer[];
  },
): Promise<number> {
  let done = false;
  const toAgy = (message: object) => {
    if (done || agy.stdin!.destroyed || agy.stdin!.writableEnded) return;
    agy.stdin!.write(`${JSON.stringify({ jsonrpc: "2.0", ...message })}\n`);
  };
  agy.stdin!.on("error", () => {});
  // The proxy's own requests to agy; their responses never reach the runner.
  let nextId = 0;
  const own = new Map<string, (response: Message) => void>();
  const request = (method: string, params: object, onResponse: (response: Message) => void) => {
    const id = `battuta-${++nextId}`;
    own.set(id, onResponse);
    toAgy({ id, method, params });
  };
  const ask = (method: string, params: object) =>
    new Promise<Message>((resolve) => request(method, params, resolve));

  let sessionId: string | undefined;
  let readonly = false;
  let failed = false;
  let lost = false;
  let cancelled = false;
  /** The runner's session/new or session/load requests: id to the loaded session id. */
  const starts = new Map<unknown, string | undefined>();
  /** The runner's one prompt; its response ends the run, so it is held while guidance is unanswered. */
  let prompt: { id: unknown; held?: Message; answered: boolean } | undefined;
  let guides = 0;
  let stopReason: unknown;
  let usage: Record<string, number> | undefined;

  const gate = createPermissionGate({
    denied: () => undefined,
    forward: channel && ((message) => channel.send(message)),
    timeoutMs: options.timeoutMs,
    onPendingChange: () => {},
  });
  const addTurn = (result: Message["result"]) => {
    stopReason = result?.stopReason ?? stopReason;
    if (isRecord(result?.usage)) {
      for (const [key, value] of Object.entries(result.usage))
        if (typeof value === "number") (usage ??= {})[key] = (usage[key] ?? 0) + value;
    }
  };
  const flush = (response: Message) => {
    if (!prompt || prompt.answered) return;
    prompt.answered = true;
    options.write(JSON.stringify(response));
    channel?.send({ type: "closed" });
  };
  const settle = () => {
    const held = prompt?.held;
    if (!held) return;
    if (cancelled) flush(held);
    else if (guides === 0)
      flush({ ...held, result: { ...held.result, stopReason, ...(usage ? { usage } : {}) } });
  };
  const cancel = (reason: string) => {
    cancelled = true;
    if (sessionId) toAgy({ method: "session/cancel", params: { sessionId } });
    gate.denyAll(reason);
    settle();
  };

  async function decide(message: Message) {
    const toolCall = isRecord(message.params?.toolCall) ? message.params.toolCall : {};
    const choices: Option[] = Array.isArray(message.params?.options)
      ? (message.params.options as Option[])
      : [];
    const toolKind = typeof toolCall.kind === "string" ? toolCall.kind : undefined;
    const toolName = typeof toolCall.name === "string" ? toolCall.name : (toolKind ?? "tool");
    const toolInput = isRecord(toolCall.args)
      ? toolCall.args
      : isRecord(toolCall.rawInput)
        ? toolCall.rawInput
        : {};
    const allow =
      !(readonly && toolKind !== undefined && READONLY_DENIED_KINDS.includes(toolKind)) &&
      (
        await gate.canUseTool(toolName, toolInput, {
          signal: new AbortController().signal,
        })
      ).behavior === "allow";
    const option = allow
      ? pick(choices, "allow_once", "allow")
      : pick(choices, "reject_once", "reject");
    toAgy({
      id: message.id,
      result: {
        outcome:
          option === undefined
            ? { outcome: "cancelled" }
            : { outcome: "selected", optionId: option.optionId },
      },
    });
  }

  /** Sets the run's model and effort on a new or loaded session before the runner may use it. */
  async function configure(): Promise<boolean> {
    for (const [configId, value] of [
      ["model", options.model],
      ["thought_level", options.effort],
    ]) {
      const response = await ask("session/set_config_option", { sessionId, configId, value });
      if (response.error) {
        options.error(
          `agy refused ${configId} ${value}: ${response.error.message ?? JSON.stringify(response.error)}`,
        );
        failed = true;
        agy.kill();
        return false;
      }
    }
    return true;
  }

  async function fromAgy(line: string, message: Message | undefined) {
    if (failed) return;
    if (message?.method === "session/request_permission" && message.id !== undefined)
      return void decide(message);
    const response = message && message.method === undefined ? message : undefined;
    if (response && starts.has(response.id)) {
      const loaded = starts.get(response.id);
      starts.delete(response.id);
      sessionId = response.result
        ? typeof response.result.sessionId === "string"
          ? response.result.sessionId
          : loaded
        : undefined;
      if (sessionId) {
        if (!(await configure())) return;
        options.write(line);
        channel?.send({ type: "started", sessionId });
        return;
      }
    }
    if (response && prompt && response.id === prompt.id) {
      if (!response.result) return flush(response);
      addTurn(response.result);
      prompt.held = response;
      return settle();
    }
    options.write(line);
  }

  const stdinLines = createInterface({ input: options.stdin })
    .on("line", (line) => {
      const message = parse(line);
      if (message?.method === "session/new") starts.set(message.id, undefined);
      else if (message?.method === "session/load")
        starts.set(
          message.id,
          typeof message.params?.sessionId === "string" ? message.params.sessionId : undefined,
        );
      else if (message?.method === "session/set_mode") readonly = message.params?.modeId === "plan";
      else if (message?.method === "session/prompt") prompt = { id: message.id, answered: false };
      // The runner sends no MCP servers; the worker's declared ones replace its empty list.
      const forwarded =
        message && (message.method === "session/new" || message.method === "session/load")
          ? JSON.stringify({
              ...message,
              params: { ...message.params, mcpServers: options.mcpServers },
            })
          : line;
      if (!done && !agy.stdin!.destroyed && !agy.stdin!.writableEnded)
        agy.stdin!.write(`${forwarded}\n`);
    })
    .on("close", () => {
      if (!agy.stdin!.destroyed && !agy.stdin!.writableEnded) agy.stdin!.end();
    });

  // In order, except the proxy's own responses, which an earlier line may be waiting for.
  let queue = Promise.resolve();
  createInterface({ input: agy.stdout! }).on("line", (line) => {
    const message = parse(line);
    const answer =
      typeof message?.id === "string" && message.method === undefined
        ? own.get(message.id)
        : undefined;
    if (answer) {
      own.delete(message!.id as string);
      return answer(message!);
    }
    queue = queue.then(() => fromAgy(line, message));
  });
  createInterface({ input: agy.stderr! }).on("line", (line) => options.error(line));

  channel?.onMessage((message) => {
    if (message.type === "answer") gate.answer(message);
    else if (message.type === "stop") cancel("stopped by the worker");
    else if (message.type === "guide" && sessionId && prompt && !prompt.answered) {
      // agy ends the current turn and continues the same conversation with this message.
      guides++;
      request(
        "session/prompt",
        { sessionId, prompt: [{ type: "text", text: message.text }] },
        (response) => {
          guides--;
          addTurn(response.result);
          settle();
        },
      );
    }
  });
  channel?.onClose(() => {
    if (prompt?.answered || failed) return;
    lost = true;
    cancel("the supervising worker disconnected");
  });

  return new Promise((resolve) => {
    const end = (code: number) => {
      if (done) return;
      done = true;
      stdinLines.close();
      for (const answer of own.values()) answer({ error: { message: "agy exited" } });
      own.clear();
      gate.denyAll("agy exited");
      void queue.then(() => {
        if (prompt?.held) flush(prompt.held);
        resolve(failed || lost || starts.size > 0 ? 1 : code);
      });
    };
    agy.on("error", (error) => {
      options.error(`failed to start agy: ${error.message}`);
      end(1);
    });
    agy.on("close", (code) => end(code ?? 1));
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = await runAgyProxy({
    argv: process.argv.slice(2),
    env: process.env,
    spawnAgy: (args) => spawn("agy", args, { stdio: ["pipe", "pipe", "pipe"] }),
    stdin: process.stdin,
    write: (line) => process.stdout.write(`${line}\n`),
    error: (line) => process.stderr.write(`${line}\n`),
  });
  // The runner may hold stdin open after agy has gone.
  process.stdin.destroy();
}

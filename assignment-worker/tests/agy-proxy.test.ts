import { spawn } from "node:child_process";
import { promises as fs } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { fileURLToPath } from "node:url";
import { afterEach, expect, test, vi } from "vitest";
import { runAgyProxy } from "../agy-proxy.ts";
import { openChannel, type ChannelServer, type ProxyMessage } from "../delegate-channel.ts";

const stubAgy = fileURLToPath(new URL("./stub-agy.ts", import.meta.url));
const ARGV = ["acp", "--model", "gemini-4-neon", "--add-dir", "/srv/a"];

let server: ChannelServer | undefined;
const cleanups: (() => Promise<unknown>)[] = [];
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  await server?.close();
  server = undefined;
});

type Line = {
  id?: unknown;
  method?: string;
  params?: Record<string, unknown>;
  result?: Record<string, unknown>;
  error?: unknown;
};

async function worker() {
  const messages: ProxyMessage[] = [];
  server = await openChannel({ onMessage: (_t, m) => messages.push(m), onDisconnect: () => {} });
  server.allow("token-1");
  return {
    messages,
    send: (message: Parameters<ChannelServer["send"]>[1]) => server!.send("token-1", message),
    env: { BATTUTA_DELEGATE_SOCKET: server.path, BATTUTA_DELEGATE_TOKEN: "token-1" },
  };
}

/** Starts the proxy over the stub, playing the package's ACP runner on its stdin and stdout. */
async function start(
  options: {
    env?: NodeJS.ProcessEnv;
    stub?: NodeJS.ProcessEnv;
    argv?: string[];
    timeoutMs?: number;
  } = {},
) {
  const dir = await fs.mkdtemp(join(tmpdir(), "agy-proxy-"));
  cleanups.push(() => fs.rm(dir, { recursive: true, force: true }));
  const log = join(dir, "agy.jsonl");
  const stdin = new PassThrough();
  const out: Line[] = [];
  const errors: string[] = [];
  const spawned: string[][] = [];
  const exit = runAgyProxy({
    argv: options.argv ?? ARGV,
    env: { BATTUTA_DELEGATE_EFFORT: "high", ...options.env },
    stdin,
    timeoutMs: options.timeoutMs,
    spawnAgy: (args) => {
      spawned.push(args);
      return spawn(process.execPath, [stubAgy, ...args], {
        env: { ...process.env, STUB_AGY_LOG: log, ...options.stub },
      });
    },
    write: (line) => out.push(JSON.parse(line) as Line),
    error: (line) => errors.push(line),
  });
  cleanups.push(async () => {
    stdin.end();
    await exit;
  });
  const request = (id: number, method: string, params: object = {}) =>
    stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
  const response = (id: number) =>
    vi.waitFor(
      () => out.find((line) => line.id === id) ?? Promise.reject(new Error(`no response ${id}`)),
    );
  const received = async () =>
    (await fs.readFile(log, "utf8").catch(() => ""))
      .split("\n")
      .filter(Boolean)
      .map((line) => JSON.parse(line) as Line);
  /** initialize, session/new and set_mode, as the runner does before its prompt. */
  const handshake = async (mode = "accept-edits") => {
    request(1, "initialize", { protocolVersion: 1 });
    request(2, "session/new", { cwd: "/srv/work", mcpServers: [] });
    const session = await response(2);
    const sessionId = session.result?.sessionId as string;
    request(3, "session/set_mode", { sessionId, modeId: mode });
    await response(3);
    return sessionId;
  };
  return { stdin, out, errors, spawned, exit, request, response, received, handshake };
}

test("the model and effort are set before the session is handed back", async () => {
  const proxy = await start();
  await proxy.handshake();
  const configs = (await proxy.received())
    .filter((line) => line.method === "session/set_config_option" || line.method === "session/new")
    .map((line) => [line.method, line.params?.configId, line.params?.value]);
  expect(configs).toEqual([
    ["session/new", undefined, undefined],
    ["session/set_config_option", "model", "gemini-4-neon"],
    ["session/set_config_option", "thought_level", "high"],
  ]);
  // The proxy's own requests are answered to it, not to the runner.
  expect(proxy.out.filter((line) => typeof line.id === "string")).toEqual([]);
});

test("agy starts with the --add-dir values and the pre-approved directories, without --model", async () => {
  const proxy = await start({ env: { BATTUTA_DELEGATE_DIRS: JSON.stringify(["/tmp/w"]) } });
  await proxy.handshake();
  expect(proxy.spawned).toEqual([["acp", "--add-dir", "/srv/a", "--add-dir", "/tmp/w"]]);
});

test("a rejected model fails the run before any prompt", async () => {
  const proxy = await start({ stub: { STUB_AGY_FAIL: "model" } });
  proxy.request(1, "initialize", { protocolVersion: 1 });
  proxy.request(2, "session/new", { cwd: "/srv/work", mcpServers: [] });
  expect(await proxy.exit).toBe(1);
  expect(proxy.errors.join("\n")).toContain("unknown model: gemini-4-neon");
  expect(proxy.out.some((line) => line.result?.sessionId)).toBe(false);
});

test("agy exiting before session/new ends the proxy with its stderr", async () => {
  const proxy = await start({ stub: { STUB_AGY_EXIT: "1" } });
  expect(await proxy.exit).not.toBe(0);
  expect(proxy.errors.join("\n")).toContain("agy: not signed in");
});

test("agy exiting 0 before answering session/new fails the proxy", async () => {
  const proxy = await start({ stub: { STUB_AGY_EXIT: "0-on-start" } });
  proxy.request(1, "initialize", { protocolVersion: 1 });
  proxy.request(2, "session/new", { cwd: "/srv/work", mcpServers: [] });
  expect(await proxy.exit).toBe(1);
});

test("a session/load is configured too, and the worker hears the run started", async () => {
  const { messages, env } = await worker();
  const proxy = await start({ env });
  proxy.request(1, "initialize", { protocolVersion: 1 });
  proxy.request(2, "session/load", { sessionId: "agy-old", cwd: "/srv/work", mcpServers: [] });
  await proxy.response(2);
  expect(
    (await proxy.received()).filter((l) => l.method === "session/set_config_option"),
  ).toHaveLength(2);
  await vi.waitFor(() =>
    expect(messages).toContainEqual({ type: "started", sessionId: "agy-old" }),
  );
});

const OPTION = { allow_once: "opt-allow", reject_once: "opt-reject" };
test.each([
  [true, "allow_once"],
  [false, "reject_once"],
] as const)("a worker answer allow=%s picks %s", async (allow, kind) => {
  const { messages, send, env } = await worker();
  const proxy = await start({ env, stub: { STUB_AGY_PERMISSION: "execute" } });
  const sessionId = await proxy.handshake();
  proxy.request(4, "session/prompt", { sessionId, prompt: [{ type: "text", text: "go" }] });
  const request = await vi.waitFor(() => {
    const found = messages.find((m) => m.type === "request");
    if (!found) throw new Error("no request");
    return found;
  });
  expect(request).toMatchObject({
    kind: "permission",
    tool: "run_command",
    input: { command: "ls" },
  });
  send({ type: "answer", id: request.id, allow, text: "" });
  await proxy.response(4);
  expect(JSON.stringify(proxy.out)).toContain(`chose ${OPTION[kind]}`);
  // The runner never sees agy's permission request.
  expect(proxy.out.some((line) => line.method === "session/request_permission")).toBe(false);
});

test("an unanswered request is rejected after the limit", async () => {
  const { messages, env } = await worker();
  const proxy = await start({ env, timeoutMs: 50, stub: { STUB_AGY_PERMISSION: "execute" } });
  const sessionId = await proxy.handshake();
  proxy.request(4, "session/prompt", { sessionId, prompt: [{ type: "text", text: "go" }] });
  await proxy.response(4);
  expect(JSON.stringify(proxy.out)).toContain("chose opt-reject");
  expect(messages.some((m) => m.type === "expired")).toBe(true);
});

test("with no worker channel every request is denied", async () => {
  const proxy = await start({ stub: { STUB_AGY_PERMISSION: "execute" } });
  const sessionId = await proxy.handshake();
  proxy.request(4, "session/prompt", { sessionId, prompt: [{ type: "text", text: "go" }] });
  await proxy.response(4);
  expect(JSON.stringify(proxy.out)).toContain("chose opt-reject");
});

test("a read-only run rejects edits without asking the worker", async () => {
  const { messages, env } = await worker();
  const proxy = await start({ env, stub: { STUB_AGY_PERMISSION: "edit" } });
  const sessionId = await proxy.handshake("plan");
  proxy.request(4, "session/prompt", { sessionId, prompt: [{ type: "text", text: "go" }] });
  await proxy.response(4);
  expect(JSON.stringify(proxy.out)).toContain("chose opt-reject");
  expect(messages.some((m) => m.type === "request")).toBe(false);
});

test("stop cancels the agy session", async () => {
  const { messages, send, env } = await worker();
  const proxy = await start({ env, stub: { STUB_AGY_PERMISSION: "execute" } });
  const sessionId = await proxy.handshake();
  proxy.request(4, "session/prompt", { sessionId, prompt: [{ type: "text", text: "go" }] });
  await vi.waitFor(() => expect(messages.some((m) => m.type === "request")).toBe(true));
  send({ type: "stop" });
  const response = await proxy.response(4);
  expect(response.result?.stopReason).toBe("cancelled");
  expect(
    (await proxy.received()).some(
      (l) => l.method === "session/cancel" && l.params?.sessionId === sessionId,
    ),
  ).toBe(true);
});

test.each([
  [{ argv: ["acp", "--model", "m", "--sandbox"] }, "unsupported agy argument: --sandbox"],
  [{ argv: ["acp"] }, "--model"],
  [{ env: { BATTUTA_DELEGATE_EFFORT: "" } }, "BATTUTA_DELEGATE_EFFORT"],
])("unknown arguments and a missing effort are refused (%o)", async (options, message) => {
  const proxy = await start(options);
  expect(await proxy.exit).toBe(1);
  expect(proxy.errors.join("\n")).toContain(message);
  expect(proxy.spawned).toEqual([]);
});

/** A worker's `harness-mcp.json` in a fresh PI_CODING_AGENT_DIR, the way setup writes it. */
async function agentDir(content?: string) {
  const dir = await fs.mkdtemp(join(tmpdir(), "agy-agent-"));
  cleanups.push(() => fs.rm(dir, { recursive: true, force: true }));
  if (content !== undefined) await fs.writeFile(join(dir, "harness-mcp.json"), content);
  return dir;
}

const DOC_SERVER = {
  type: "http",
  name: "battuta-doc",
  url: "http://127.0.0.1:8903/mcp",
  headers: [],
};

test("the worker's declared servers replace the runner's empty list on session/new and session/load", async () => {
  const dir = await agentDir(
    JSON.stringify({ servers: [{ name: "battuta-doc", url: DOC_SERVER.url, timeout: 1020000 }] }),
  );
  const proxy = await start({ env: { PI_CODING_AGENT_DIR: dir } });
  const sessionId = await proxy.handshake();
  proxy.request(4, "session/load", { sessionId, cwd: "/srv/work", mcpServers: [] });
  await proxy.response(4);
  const started = (await proxy.received()).filter(
    (line) => line.method === "session/new" || line.method === "session/load",
  );
  expect(started.map((line) => line.params?.mcpServers)).toEqual([[DOC_SERVER], [DOC_SERVER]]);
});

test("without a harness file the runner's servers pass through unchanged", async () => {
  const proxy = await start({ env: { PI_CODING_AGENT_DIR: await agentDir() } });
  await proxy.handshake();
  const created = (await proxy.received()).find((line) => line.method === "session/new");
  expect(created?.params?.mcpServers).toEqual([]);
});

test("a harness file that does not match the shape fails the run before agy starts", async () => {
  const proxy = await start({
    env: { PI_CODING_AGENT_DIR: await agentDir('{"servers":"battuta-doc"}') },
  });
  expect(await proxy.exit).toBe(1);
  expect(proxy.errors.join("\n")).toContain("harness-mcp.json must be");
  expect(proxy.spawned).toEqual([]);
});

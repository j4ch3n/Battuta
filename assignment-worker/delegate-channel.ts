import { randomBytes, timingSafeEqual } from "node:crypto";
import { promises as fs } from "node:fs";
import { createServer, connect, type Socket } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { EFFORTS, type Effort } from "./contracts.ts";

/** What a delegated run's launcher and Claude proxy tell their worker. */
export type ProxyMessage =
  /** A launcher only reports its group; the worker's messages go to the harness's own connection. */
  | { type: "hello"; token: string; role?: "launcher" }
  /** From the launcher: the harness leads this process group. */
  | { type: "launched"; pgid: number }
  | { type: "started"; sessionId: string }
  | { type: "request"; id: string; kind: "question"; questions: unknown }
  | {
      type: "request";
      id: string;
      kind: "permission";
      tool: string;
      input: Record<string, unknown>;
      path?: string;
    }
  | { type: "expired"; id: string }
  | { type: "closed" };

/** What the worker tells the proxy of its running Claude session. */
export type WorkerMessage =
  | { type: "answer"; id: string; allow: boolean; text: string }
  | { type: "guide"; text: string }
  | { type: "stop" };

export interface ChannelServer {
  path: string;
  /** Accept connections that greet with this run token; several tokens may be live at once. */
  allow(token: string): void;
  /** Stop accepting this token and drop its connection. */
  revoke(token: string): void;
  /** Writes to the token's latest connection; false when it has none. */
  send(token: string, message: WorkerMessage): boolean;
  close(): Promise<void>;
}

export interface ChannelClient {
  send(message: ProxyMessage): void;
  onMessage(handler: (message: WorkerMessage) => void): void;
  onClose(handler: () => void): void;
  close(): void;
}

/** Newline-delimited JSON lines from a socket; lines that are not JSON objects are dropped. */
export function readLines(socket: Socket, handler: (value: Record<string, unknown>) => void) {
  const lines = createInterface({ input: socket });
  // readline re-emits the socket's errors; the socket's own handler already closes it.
  lines.on("error", () => {});
  lines.on("line", (line) => {
    try {
      const value: unknown = JSON.parse(line);
      if (typeof value === "object" && value !== null && !Array.isArray(value))
        handler(value as Record<string, unknown>);
    } catch {
      // A malformed line carries nothing to act on.
    }
  });
}

const write = (socket: Socket, message: object) => socket.write(`${JSON.stringify(message)}\n`);

function sameToken(expected: string, given: unknown): boolean {
  if (typeof given !== "string") return false;
  const a = Buffer.from(expected);
  const b = Buffer.from(given);
  return a.length === b.length && timingSafeEqual(a, b);
}

/**
 * The worker's end: a Unix socket private to this worker process. Only a connection whose first line is a
 * `hello` with an allowed run token is kept; everything else is disconnected. Each token's latest connection
 * is the one the worker talks to.
 */
export async function openChannel(handlers: {
  onMessage(token: string, message: Exclude<ProxyMessage, { type: "hello" }>): void;
  onDisconnect(token: string): void;
}): Promise<ChannelServer> {
  const path = join(
    tmpdir(),
    `battuta-delegate-${process.pid}-${randomBytes(6).toString("hex")}.sock`,
  );
  const allowed = new Set<string>();
  const latest = new Map<string, Socket>();
  const sockets = new Set<Socket>();
  const server = createServer((socket) => {
    sockets.add(socket);
    socket.on("error", () => socket.destroy());
    let token: string | undefined;
    let launcher = false;
    readLines(socket, (value) => {
      if (token === undefined) {
        token =
          value.type === "hello" ? [...allowed].find((t) => sameToken(t, value.token)) : undefined;
        if (token === undefined) {
          token = "";
          socket.destroy();
          return;
        }
        launcher = value.type === "hello" && value.role === "launcher";
        if (launcher) return;
        latest.set(token, socket);
        return;
      }
      // Only a launcher reports a process group: the harness and its commands share the token, not the role.
      if (value.type === "launched" && !launcher) return;
      if (token && allowed.has(token))
        handlers.onMessage(token, value as Exclude<ProxyMessage, { type: "hello" }>);
    });
    socket.on("close", () => {
      sockets.delete(socket);
      if (!token || latest.get(token) !== socket) return;
      latest.delete(token);
      handlers.onDisconnect(token);
    });
  });
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(path, resolve);
  });
  await fs.chmod(path, 0o600);
  return {
    path,
    allow(token) {
      allowed.add(token);
    },
    revoke(token) {
      allowed.delete(token);
      const dropped = latest.get(token);
      latest.delete(token);
      dropped?.destroy();
    },
    send(token, message) {
      const socket = latest.get(token);
      if (!socket) return false;
      write(socket, message);
      return true;
    },
    async close() {
      allowed.clear();
      latest.clear();
      for (const socket of sockets) socket.destroy();
      await new Promise<void>((resolve) => server.close(() => resolve()));
      await fs.rm(path, { force: true });
    },
  };
}

/** The proxy's end: connects to its worker's socket and greets with the run's token. */
export async function connectChannel(
  path: string,
  token: string,
  role?: "launcher",
): Promise<ChannelClient> {
  const socket = connect(path);
  await new Promise<void>((resolve, reject) => {
    socket.once("connect", resolve);
    socket.once("error", reject);
  });
  socket.on("error", () => socket.destroy());
  write(socket, role ? { type: "hello", token, role } : { type: "hello", token });
  return {
    send: (message) => void (socket.writable && write(socket, message)),
    onMessage: (handler) => readLines(socket, (value) => handler(value as WorkerMessage)),
    onClose: (handler) => void socket.on("close", handler),
    close: () => socket.end(),
  };
}

/** The pre-approved directories the worker gives a run, beyond its own `--add-dir` arguments. */
export function delegateDirs(env: NodeJS.ProcessEnv): string[] {
  if (!env.BATTUTA_DELEGATE_DIRS) return [];
  const dirs: unknown = JSON.parse(env.BATTUTA_DELEGATE_DIRS);
  if (!Array.isArray(dirs) || !dirs.every((dir) => typeof dir === "string"))
    throw new Error("BATTUTA_DELEGATE_DIRS must be a JSON array of paths");
  return dirs;
}

/** The reasoning effort the worker's table gives a run; a run never starts without one. */
export function delegateEffort(env: NodeJS.ProcessEnv): Effort {
  const effort = env.BATTUTA_DELEGATE_EFFORT as Effort;
  if (!EFFORTS.includes(effort))
    throw new Error(`BATTUTA_DELEGATE_EFFORT must be one of ${EFFORTS.join(", ")}`);
  return effort;
}

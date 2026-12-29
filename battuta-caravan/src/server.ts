import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { HandlerResult } from "./handler.ts";
import type { Redact } from "./redact.ts";

/** The listener binds to loopback only. The host is fixed, not configurable, so it cannot be exposed. */
export const LISTEN_HOST = "127.0.0.1";
export const LISTEN_PORT = 8909;

const READ_PATH = "/read";
const MAX_BODY_BYTES = 16 * 1024;

export interface CaravanServerOptions {
  readonly read: (link: string) => Promise<HandlerResult>;
  readonly redact: Redact;
  readonly log: (line: string) => void;
}

/**
 * Serves POST /read with a JSON body { "url": "..." }. It answers { "title", "text" } on success
 * and { "error" } otherwise. Error text is redacted before it is logged or sent.
 */
export function createCaravanServer(options: CaravanServerOptions): Server {
  return createServer((request, response) => {
    void handle(request, response, options);
  });
}

/** Binds the server to loopback on the given port. Tests pass port 0 to avoid the fixed port. */
export function listenOnLoopback(server: Server, port: number = LISTEN_PORT): Promise<void> {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, LISTEN_HOST, () => {
      server.off("error", reject);
      resolve();
    });
  });
}

async function handle(
  request: IncomingMessage,
  response: ServerResponse,
  options: CaravanServerOptions,
): Promise<void> {
  if (request.url !== READ_PATH) {
    return send(response, 404, { error: "not found" });
  }
  if (request.method !== "POST") {
    return send(response, 405, { error: "use POST" });
  }
  let link: string;
  try {
    link = linkFrom(await readBody(request));
  } catch {
    return send(response, 400, { error: 'body must be JSON with a "url" string' });
  }
  try {
    const result = await options.read(link);
    return send(response, 200, { title: result.title, text: result.text });
  } catch (error) {
    const message = options.redact(messageOf(error));
    options.log(`read failed: ${message}`);
    return send(response, 502, { error: message });
  }
}

async function readBody(request: IncomingMessage): Promise<string> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of request) {
    const buffer = Buffer.from(chunk as Buffer);
    size += buffer.length;
    if (size > MAX_BODY_BYTES) {
      throw new Error("body too large");
    }
    chunks.push(buffer);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function linkFrom(body: string): string {
  const parsed: unknown = JSON.parse(body);
  if (typeof parsed !== "object" || parsed === null || !("url" in parsed)) {
    throw new Error("missing url");
  }
  const { url } = parsed;
  if (typeof url !== "string") {
    throw new Error("url is not a string");
  }
  return url;
}

function send(response: ServerResponse, status: number, body: unknown): void {
  response.writeHead(status, { "content-type": "application/json" });
  response.end(JSON.stringify(body));
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

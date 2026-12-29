import { request as httpRequest, type ClientRequest, type IncomingMessage } from "node:http";
import { Agent as HttpsAgent, request as httpsRequest } from "node:https";
import type { Socket } from "node:net";
import { Readable } from "node:stream";
import { connect as tlsConnect, type TLSSocket } from "node:tls";
import type { CaravanFetch } from "./handler.ts";

/** The variable that names Caravan's only outbound route. Its value is never logged or echoed. */
export const PROXY_ENV = "BATTUTA_CARAVAN_PROXY_URL";

const DEFAULT_TIMEOUT_MS = 30_000;
const MAX_REDIRECTS = 5;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const NULL_BODY_STATUSES = new Set([204, 205, 304]);

/** A startup failure. Its message names the variable and never includes the value. */
export class CaravanStartupError extends Error {}

export interface ProxiedFetchOptions {
  /** Longest silence from the proxy or origin before a request fails. */
  readonly timeoutMs?: number;
}

interface ProxyEndpoint {
  readonly host: string;
  readonly port: number;
  readonly authorization?: string;
  readonly timeoutMs: number;
}

/** Reads the proxy URL. A missing, blank or non-http value stops startup, with no direct fallback. */
export function readProxyUrl(env: Readonly<Record<string, string | undefined>>): URL {
  const value = env[PROXY_ENV]?.trim() ?? "";
  if (value === "") {
    throw new CaravanStartupError(
      `${PROXY_ENV} is required. Set it to the HTTP proxy URL; Caravan does not connect directly.`,
    );
  }
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new CaravanStartupError(`${PROXY_ENV} is not a valid URL`);
  }
  if (url.protocol !== "http:" || url.hostname === "") {
    throw new CaravanStartupError(`${PROXY_ENV} must be an http:// URL with a host`);
  }
  return url;
}

/**
 * The only transport Caravan uses. Every request, redirect hops included, goes to the proxy:
 * plain http in absolute form, and https through a CONNECT tunnel with TLS inside it. It never
 * connects to an origin directly and has no fallback.
 */
export function createProxiedFetch(proxyUrl: URL, options: ProxiedFetchOptions = {}): CaravanFetch {
  const proxy = endpointOf(proxyUrl, options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  return async (input, init) => {
    const base = input instanceof Request ? input : undefined;
    const method = (init?.method ?? base?.method ?? "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD") {
      throw new Error(`Caravan sends only GET and HEAD requests, not ${method}`);
    }
    if (init?.body != null) {
      throw new Error("Caravan sends requests without a body");
    }
    const headers = new Headers(base?.headers);
    new Headers(init?.headers).forEach((value, name) => headers.set(name, value));
    const plainHeaders = Object.fromEntries(headers);
    let target = new URL(
      typeof input === "string" ? input : input instanceof URL ? input.href : input.url,
    );

    for (let hop = 0; ; hop += 1) {
      const response = await send(proxy, target, method, plainHeaders);
      const status = response.statusCode ?? 0;
      if (status === 407) {
        response.resume();
        throw proxyError(target, "the proxy requires authentication (HTTP 407)");
      }
      const location = response.headers.location;
      if (REDIRECT_STATUSES.has(status) && location !== undefined) {
        response.resume();
        if (hop >= MAX_REDIRECTS) {
          throw proxyError(target, `more than ${MAX_REDIRECTS} redirects`);
        }
        target = new URL(location, target);
        if (target.protocol !== "http:" && target.protocol !== "https:") {
          throw new Error("Refused a redirect to a link that is not http or https");
        }
        continue;
      }
      return toResponse(response, status);
    }
  };
}

/** Decodes one percent-encoded credential part. Malformed encoding is kept as written. */
export function decodeUrlPart(part: string): string {
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
}

function endpointOf(url: URL, timeoutMs: number): ProxyEndpoint {
  const hasCredentials = url.username !== "" || url.password !== "";
  const authorization = hasCredentials
    ? `Basic ${Buffer.from(`${decodeUrlPart(url.username)}:${decodeUrlPart(url.password)}`).toString("base64")}`
    : undefined;
  return {
    host: url.hostname.replace(/^\[(.*)\]$/, "$1"),
    port: Number(url.port === "" ? 80 : url.port),
    authorization,
    timeoutMs,
  };
}

function send(
  proxy: ProxyEndpoint,
  target: URL,
  method: string,
  headers: Record<string, string>,
): Promise<IncomingMessage> {
  const attempt =
    target.protocol === "https:"
      ? viaTunnel(proxy, target, method, headers)
      : viaProxy(proxy, target, method, headers);
  return attempt.catch((error: unknown) => {
    throw proxyError(target, reasonOf(error));
  });
}

function viaProxy(
  proxy: ProxyEndpoint,
  target: URL,
  method: string,
  headers: Record<string, string>,
): Promise<IncomingMessage> {
  return new Promise((resolve, reject) => {
    const request = httpRequest({
      host: proxy.host,
      port: proxy.port,
      method,
      path: target.href,
      headers: withProxyAuth(proxy, { ...headers, host: target.host }),
    });
    armTimeout(request, proxy.timeoutMs);
    request.once("error", reject);
    request.once("response", resolve);
    request.end();
  });
}

async function viaTunnel(
  proxy: ProxyEndpoint,
  target: URL,
  method: string,
  headers: Record<string, string>,
): Promise<IncomingMessage> {
  const port = Number(target.port === "" ? 443 : target.port);
  const socket = await openTunnel(proxy, target.hostname, port);
  // The agent hands the request the tunnel's TLS socket, so the request never opens its own connection.
  const agent = new HttpsAgent({ keepAlive: false });
  agent.createConnection = () => socket;
  return new Promise((resolve, reject) => {
    const request = httpsRequest({
      host: target.hostname,
      port,
      method,
      path: `${target.pathname}${target.search}`,
      headers,
      agent,
    });
    armTimeout(request, proxy.timeoutMs);
    request.once("error", reject);
    request.once("response", resolve);
    request.end();
  });
}

/** Opens a CONNECT tunnel through the proxy and runs TLS inside it, verifying the origin's certificate. */
async function openTunnel(
  proxy: ProxyEndpoint,
  hostname: string,
  port: number,
): Promise<TLSSocket> {
  const authority = `${hostname}:${port}`;
  const tunnel = await new Promise<Socket>((resolve, reject) => {
    const request = httpRequest({
      host: proxy.host,
      port: proxy.port,
      method: "CONNECT",
      path: authority,
      headers: withProxyAuth(proxy, { host: authority }),
    });
    armTimeout(request, proxy.timeoutMs);
    request.once("error", reject);
    request.once("connect", (response, socket, head) => {
      const status = response.statusCode ?? 0;
      if (status !== 200) {
        socket.destroy();
        reject(
          new Error(
            status === 407
              ? "the proxy requires authentication (HTTP 407)"
              : `the proxy refused the tunnel (HTTP ${status})`,
          ),
        );
        return;
      }
      if (head.length > 0) {
        socket.unshift(head);
      }
      request.setTimeout(0);
      resolve(socket);
    });
    request.end();
  });
  return new Promise((resolve, reject) => {
    const secure = tlsConnect({ socket: tunnel, servername: hostname });
    secure.once("error", reject);
    secure.once("secureConnect", () => resolve(secure));
  });
}

function toResponse(message: IncomingMessage, status: number): Response {
  const headers = new Headers();
  for (const [name, value] of Object.entries(message.headers)) {
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item !== undefined) {
        headers.append(name, item);
      }
    }
  }
  if (NULL_BODY_STATUSES.has(status)) {
    message.resume();
    return new Response(null, { status, headers });
  }
  return new Response(Readable.toWeb(message) as ReadableStream, { status, headers });
}

function armTimeout(request: ClientRequest, timeoutMs: number): void {
  request.setTimeout(timeoutMs, () => {
    request.destroy(new Error(`no data for ${timeoutMs} ms`));
  });
}

function withProxyAuth(
  proxy: ProxyEndpoint,
  headers: Record<string, string>,
): Record<string, string> {
  return proxy.authorization === undefined
    ? headers
    : { ...headers, "proxy-authorization": proxy.authorization };
}

function proxyError(target: URL, reason: string): Error {
  return new Error(`Could not fetch ${target.hostname} through the proxy: ${reason}`);
}

function reasonOf(error: unknown): string {
  if (error instanceof Error) {
    const code = (error as NodeJS.ErrnoException).code;
    return code ?? error.message;
  }
  return String(error);
}

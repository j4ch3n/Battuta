import { request as httpRequest, type ClientRequest, type IncomingMessage } from "node:http";
import { Agent as HttpsAgent, request as httpsRequest } from "node:https";
import type { Socket } from "node:net";
import { Readable } from "node:stream";
import { connect as tlsConnect, type TLSSocket } from "node:tls";
import type { CaravanFetch } from "./handler.ts";
import { hostCovers } from "./match.ts";

/** The variable that names Caravan's only outbound route. Its value is never logged or echoed. */
export const PROXY_ENV = "BATTUTA_CARAVAN_PROXY_URL";

const DEFAULT_TIMEOUT_MS = 30_000;
const MAX_REDIRECTS = 5;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const NULL_BODY_STATUSES = new Set([204, 205, 304]);
const ABORTED = "the request was aborted";

/** A startup failure. Its message names the variable and never includes the value. */
export class CaravanStartupError extends Error {}

export interface ProxiedFetchOptions {
  /** Longest silence from the proxy or origin before a request fails. */
  readonly timeoutMs?: number;
  /**
   * Hosts a redirect may reach, besides the request's own host and its subdomains: the hosts the
   * owning site entry lists. A listed host also covers its subdomains.
   */
  readonly redirectHosts?: readonly string[];
}

/** TEST ONLY options: the production options plus a PEM certificate trusted for origin TLS. */
export interface TestProxiedFetchOptions extends ProxiedFetchOptions {
  readonly testOnlyCa?: string;
}

interface ProxyEndpoint {
  readonly host: string;
  readonly port: number;
  readonly authorization?: string;
  readonly timeoutMs: number;
}

/**
 * One request as it leaves Caravan: its method, headers, optional string body, abort signal, and
 * the test-only CA for origin TLS.
 */
interface Exchange {
  readonly method: string;
  readonly headers: Record<string, string>;
  readonly body?: string;
  readonly signal?: AbortSignal;
  readonly testOnlyCa?: string;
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
 * connects to an origin directly and has no fallback. It sends GET, HEAD and POST (string body
 * only), and follows a redirect only to the request's own host or to a host it is allowed to reach.
 */
export function createProxiedFetch(proxyUrl: URL, options: ProxiedFetchOptions = {}): CaravanFetch {
  return buildProxiedFetch(proxyUrl, options);
}

/**
 * TEST ONLY. The same transport as createProxiedFetch, plus a test-only CA for origin TLS. Only the
 * tests import it; startup and the entry points never do.
 */
export function createProxiedFetchForTests(
  proxyUrl: URL,
  options: TestProxiedFetchOptions = {},
): CaravanFetch {
  return buildProxiedFetch(proxyUrl, options);
}

function buildProxiedFetch(proxyUrl: URL, options: TestProxiedFetchOptions): CaravanFetch {
  const proxy = endpointOf(proxyUrl, options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  const redirectHosts = options.redirectHosts ?? [];
  return async (input, init) => {
    const base = input instanceof Request ? input : undefined;
    const method = (init?.method ?? base?.method ?? "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD" && method !== "POST") {
      throw new Error(`Caravan sends only GET, HEAD and POST requests, not ${method}`);
    }
    const body = bodyOf(method, init, base);
    const headers = new Headers(base?.headers);
    new Headers(init?.headers).forEach((value, name) => headers.set(name, value));
    if (body !== undefined) {
      headers.set("content-length", String(Buffer.byteLength(body)));
    }
    const plainHeaders = Object.fromEntries(headers);
    const signal = init?.signal ?? base?.signal ?? undefined;
    let target = new URL(
      typeof input === "string" ? input : input instanceof URL ? input.href : input.url,
    );
    const origin = target.hostname;

    for (let hop = 0; ; hop += 1) {
      if (signal?.aborted) {
        throw proxyError(target, ABORTED);
      }
      const response = await send(proxy, target, {
        method,
        headers: plainHeaders,
        body,
        signal,
        testOnlyCa: options.testOnlyCa,
      });
      const status = response.statusCode ?? 0;
      if (status === 407) {
        response.resume();
        throw proxyError(target, "the proxy requires authentication (HTTP 407)");
      }
      const location = response.headers.location;
      if (REDIRECT_STATUSES.has(status) && location !== undefined) {
        response.resume();
        if (method === "POST") {
          throw proxyError(target, `a redirect (HTTP ${status}) to a POST is not followed`);
        }
        if (hop >= MAX_REDIRECTS) {
          throw proxyError(target, `more than ${MAX_REDIRECTS} redirects`);
        }
        const next = new URL(location, target);
        if (next.protocol !== "http:" && next.protocol !== "https:") {
          throw new Error("Refused a redirect to a link that is not http or https");
        }
        if (!redirectAllowed(origin, redirectHosts, next.hostname)) {
          throw proxyError(target, `a redirect to ${next.hostname} is not listed for this site`);
        }
        target = next;
        continue;
      }
      return toResponse(response, status, target, signal);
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

/** The body to send, or undefined. Only POST carries one, and only as a string. */
function bodyOf(
  method: string,
  init: RequestInit | undefined,
  base: Request | undefined,
): string | undefined {
  const body = init?.body !== undefined ? init.body : base?.body;
  if (body === undefined || body === null) {
    return undefined;
  }
  if (method !== "POST") {
    throw new Error("Caravan sends a request body only with POST");
  }
  if (typeof body !== "string") {
    throw new Error("Caravan sends only string request bodies");
  }
  return body;
}

/** A redirect may reach the request's own host, a subdomain of it, or a host its site entry lists. */
function redirectAllowed(origin: string, listed: readonly string[], host: string): boolean {
  return hostCovers(host, origin) || listed.some((item) => hostCovers(host, item));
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

function send(proxy: ProxyEndpoint, target: URL, exchange: Exchange): Promise<IncomingMessage> {
  const attempt =
    target.protocol === "https:"
      ? viaTunnel(proxy, target, exchange)
      : viaProxy(proxy, target, exchange);
  return attempt.catch((error: unknown) => {
    throw proxyError(target, exchange.signal?.aborted ? ABORTED : reasonOf(error));
  });
}

function viaProxy(proxy: ProxyEndpoint, target: URL, exchange: Exchange): Promise<IncomingMessage> {
  return new Promise((resolve, reject) => {
    const request = httpRequest({
      host: proxy.host,
      port: proxy.port,
      method: exchange.method,
      path: target.href,
      headers: withProxyAuth(proxy, { ...exchange.headers, host: target.host }),
      signal: exchange.signal,
    });
    armTimeout(request, proxy.timeoutMs);
    request.on("error", reject);
    request.once("response", resolve);
    request.end(exchange.body);
  });
}

async function viaTunnel(
  proxy: ProxyEndpoint,
  target: URL,
  exchange: Exchange,
): Promise<IncomingMessage> {
  const port = Number(target.port === "" ? 443 : target.port);
  const socket = await openTunnel(proxy, target.hostname, port, exchange);
  // The agent hands the request the tunnel's TLS socket, so the request never opens its own connection.
  const agent = new HttpsAgent({ keepAlive: false });
  agent.createConnection = () => socket;
  return new Promise((resolve, reject) => {
    const request = httpsRequest({
      host: target.hostname,
      port,
      method: exchange.method,
      path: `${target.pathname}${target.search}`,
      headers: exchange.headers,
      agent,
      signal: exchange.signal,
    });
    armTimeout(request, proxy.timeoutMs);
    request.on("error", reject);
    request.once("response", resolve);
    request.end(exchange.body);
  });
}

/** Opens a CONNECT tunnel through the proxy and runs TLS inside it, verifying the origin's certificate. */
async function openTunnel(
  proxy: ProxyEndpoint,
  hostname: string,
  port: number,
  exchange: Exchange,
): Promise<TLSSocket> {
  const { signal } = exchange;
  const authority = `${hostname}:${port}`;
  const tunnel = await new Promise<Socket>((resolve, reject) => {
    const request = httpRequest({
      host: proxy.host,
      port: proxy.port,
      method: "CONNECT",
      path: authority,
      headers: withProxyAuth(proxy, { host: authority }),
      signal,
    });
    armTimeout(request, proxy.timeoutMs);
    request.on("error", reject);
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
    // Verification stays on. testOnlyCa is undefined outside tests, so the system trust store applies.
    const secure = tlsConnect({ socket: tunnel, servername: hostname, ca: exchange.testOnlyCa });
    // The TLS handshake has no other timer: a proxy that goes silent after CONNECT must not hang the read.
    // An abort during the handshake must also end both sockets here.
    const finish = () => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
    };
    const fail = (error: Error) => {
      finish();
      tunnel.destroy();
      secure.destroy();
      reject(error);
    };
    const timer = setTimeout(
      () => fail(new Error(`no data for ${proxy.timeoutMs} ms`)),
      proxy.timeoutMs,
    );
    const onAbort = () => fail(new Error(ABORTED));
    secure.on("error", (error) => {
      finish();
      reject(error);
    });
    secure.once("secureConnect", () => {
      finish();
      resolve(secure);
    });
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function toResponse(
  message: IncomingMessage,
  status: number,
  target: URL,
  signal: AbortSignal | undefined,
): Response {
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
  signal?.addEventListener("abort", () => message.destroy(proxyError(target, ABORTED)), {
    once: true,
  });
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

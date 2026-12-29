import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";

/** The fake credential used in every test. It is not a real proxy value. */
export const FAKE_USER = "user";
export const FAKE_PASS = "FAKEPASS";
export const FAKE_AUTH = `Basic ${Buffer.from(`${FAKE_USER}:${FAKE_PASS}`).toString("base64")}`;

export interface RecordedReply {
  readonly status?: number;
  readonly type?: string;
  readonly body: string;
  readonly location?: string;
}

/**
 * How the stub answers CONNECT: "accept" opens the tunnel, records the first byte the client
 * sends (0x16 is a TLS handshake record) and closes it; "refuse" answers 403; "silent" never answers.
 */
export type ConnectMode = "accept" | "refuse" | "silent";

export interface StubProxy {
  readonly url: string;
  readonly port: number;
  /** One entry per request or CONNECT, e.g. "GET http://a.test/" or "CONNECT a.test:443". */
  readonly seen: string[];
  /** First byte of each tunnel's payload. */
  readonly tunnelBytes: number[];
  close(): Promise<void>;
}

export interface StubOptions {
  /** Recorded replies keyed by the absolute URL the proxy receives. Anything else is a 404. */
  readonly replies?: Readonly<Record<string, RecordedReply>>;
  readonly connect?: ConnectMode;
  /** Requests with a different Proxy-Authorization are answered 407. */
  readonly requireAuth?: boolean;
  /** Requests answered with silence, for timeout tests. */
  readonly silent?: boolean;
}

/** A local HTTP proxy on 127.0.0.1 with an ephemeral port. It makes no outbound connections. */
export async function startStubProxy(options: StubOptions = {}): Promise<StubProxy> {
  const seen: string[] = [];
  const tunnelBytes: number[] = [];
  const server: Server = createServer((request, response) => {
    seen.push(`${request.method} ${request.url}`);
    if (options.requireAuth && request.headers["proxy-authorization"] !== FAKE_AUTH) {
      response.writeHead(407).end();
      return;
    }
    if (options.silent) {
      return;
    }
    const reply = request.url ? options.replies?.[request.url] : undefined;
    if (!reply) {
      response.writeHead(404, { "content-type": "text/plain" }).end("not recorded");
      return;
    }
    response.writeHead(reply.status ?? 200, {
      "content-type": reply.type ?? "text/html; charset=utf-8",
      ...(reply.location ? { location: reply.location } : {}),
    });
    response.end(reply.body);
  });

  server.on("connect", (request, socket) => {
    seen.push(`CONNECT ${request.url}`);
    if (options.requireAuth && request.headers["proxy-authorization"] !== FAKE_AUTH) {
      socket.end("HTTP/1.1 407 Proxy Authentication Required\r\n\r\n");
      return;
    }
    const mode = options.connect ?? "accept";
    if (mode === "refuse") {
      socket.end("HTTP/1.1 403 Forbidden\r\n\r\n");
      return;
    }
    if (mode === "silent") {
      return;
    }
    socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
    socket.once("data", (chunk: Buffer) => {
      tunnelBytes.push(chunk[0] ?? -1);
      socket.destroy();
    });
    socket.on("error", () => {});
  });

  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:${port}`,
    port,
    seen,
    tunnelBytes,
    close: () =>
      new Promise((resolve) => {
        server.closeAllConnections();
        server.close(() => resolve());
      }),
  };
}

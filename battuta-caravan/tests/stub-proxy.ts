import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { createServer as createHttpsServer } from "node:https";
import type { AddressInfo, Socket } from "node:net";
import type { TestOrigin } from "./origin-tls.ts";

/** The fake credential used in every test. It is not a real proxy value. */
export const FAKE_USER = "user";
export const FAKE_PASS = "FAKEPASS";
export const FAKE_AUTH = `Basic ${Buffer.from(`${FAKE_USER}:${FAKE_PASS}`).toString("base64")}`;

export interface RecordedReply {
  readonly status?: number;
  readonly type?: string;
  readonly body: string;
  readonly location?: string;
  /** Sends the headers and body, then never ends the response, for abort-while-reading tests. */
  readonly stall?: boolean;
}

/**
 * How the stub answers CONNECT: "accept" opens the tunnel. Without `terminateTls` it records the first
 * byte the client sends (0x16 is a TLS handshake record) and closes it; with it, TLS runs inside the
 * tunnel. "refuse" answers 403; "silent" never answers.
 */
export type ConnectMode = "accept" | "refuse" | "silent" | "stall";

export interface StubProxy {
  readonly url: string;
  readonly port: number;
  /** One entry per request or CONNECT, e.g. "GET http://a.test/" or "CONNECT a.test:443". */
  readonly seen: string[];
  /** The body each plain request carried, in the same order as `seen`. Empty when it had none. */
  readonly bodies: string[];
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
  /**
   * With "accept", terminates TLS inside each tunnel using this test-only origin identity, so the
   * requests the client sends through it are read. They are recorded with their https:// URLs.
   */
  readonly terminateTls?: TestOrigin;
}

/** A local HTTP proxy on 127.0.0.1 with an ephemeral port. It makes no outbound connections. */
export async function startStubProxy(options: StubOptions = {}): Promise<StubProxy> {
  const seen: string[] = [];
  const bodies: string[] = [];
  const tunnelBytes: number[] = [];
  const server: Server = createServer((request, response) => {
    record(request, response, false);
  });
  const tlsServer = options.terminateTls
    ? createHttpsServer(
        { cert: options.terminateTls.cert, key: options.terminateTls.key },
        (request, response) => {
          record(request, response, true);
        },
      )
    : undefined;

  function record(request: IncomingMessage, response: ServerResponse, secure: boolean): void {
    const url = secure ? `https://${request.headers.host}${request.url}` : request.url;
    seen.push(`${request.method} ${url}`);
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => chunks.push(chunk));
    request.on("end", () => {
      bodies.push(Buffer.concat(chunks).toString("utf8"));
      answer(request.headers, url, response);
    });
  }

  function answer(
    headers: Record<string, string | string[] | undefined>,
    url: string | undefined,
    response: ServerResponse,
  ): void {
    if (options.requireAuth && headers["proxy-authorization"] !== FAKE_AUTH) {
      response.writeHead(407).end();
      return;
    }
    if (options.silent) {
      return;
    }
    const reply = url ? options.replies?.[url] : undefined;
    if (!reply) {
      response.writeHead(404, { "content-type": "text/plain" }).end("not recorded");
      return;
    }
    response.writeHead(reply.status ?? 200, {
      "content-type": reply.type ?? "text/html; charset=utf-8",
      ...(reply.location ? { location: reply.location } : {}),
    });
    if (reply.stall) {
      response.write(reply.body);
    } else {
      response.end(reply.body);
    }
  }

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
    if (mode === "stall") {
      // Tunnel opened, then nothing: the TLS handshake never gets a reply.
      socket.on("error", () => {});
      return;
    }
    if (tlsServer) {
      tlsServer.emit("connection", socket);
      return;
    }
    socket.once("data", (chunk: Buffer) => {
      tunnelBytes.push(chunk[0] ?? -1);
      socket.destroy();
    });
    socket.on("error", () => {});
  });

  // Tunnels leave HTTP's connection tracking, so every raw socket is tracked to let close() finish.
  const sockets = new Set<Socket>();
  server.on("connection", (socket) => {
    sockets.add(socket);
    socket.once("close", () => sockets.delete(socket));
  });

  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  return {
    url: `http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:${port}`,
    port,
    seen,
    bodies,
    tunnelBytes,
    close: () =>
      new Promise((resolve) => {
        server.closeAllConnections();
        for (const socket of sockets) {
          socket.destroy();
        }
        server.close(() => resolve());
      }),
  };
}

import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { test } from "node:test";

/**
 * Opt-in check of the real pi-web-access package. It runs only when FIS_PI_WEB_ACCESS_DIR names a
 * scratch directory where `npm install pi-web-access@0.49.0` was run. CI never installs the package,
 * so without that variable the test is reported as skipped with the reason NOT RUN.
 *
 * It loads the shipped profile config (bots/cos-bot/.pi/web-search.json) through the package's own
 * config reader, then calls fetch_content. The package's direct page attempt goes to a stub proxy
 * that refuses it, so no real host is contacted. The fallback reaches a stub Caravan reader on
 * loopback, which must receive exactly the request the shipped customFetchProviders entry describes.
 *
 * Test-local changes to the shipped file: the reader address is moved to a free 9xxx loopback port,
 * and two top-level keys are added (a stub proxy, and trustEnvProxy so the package does not resolve
 * the link locally). FIS_WEB_SEARCH_CONFIG may name another base file, used to show the nested layout fails.
 */

const SHIPPED_CONFIG = fileURLToPath(
  new URL("../../bots/cos-bot/.pi/web-search.json", import.meta.url),
);
const SHIPPED_READER_URL = "http://127.0.0.1:8909/read";
const LINK = "https://x.com/example_user/article/1234567891";
const READER_TEXT = "Stub Caravan reader text";
const FIRST_TEST_PORT = 9900;
const LAST_TEST_PORT = 9999;

const SKIP_REASON = process.env.FIS_PI_WEB_ACCESS_DIR
  ? false
  : "NOT RUN: FIS_PI_WEB_ACCESS_DIR is unset (point it at a scratch install of pi-web-access 0.49.0)";

/** Claims the first free port in the 9xxx range on loopback, as test servers must. */
async function listenOnFreeTestPort(server: Server): Promise<number> {
  for (let port = FIRST_TEST_PORT; port <= LAST_TEST_PORT; port += 1) {
    try {
      await new Promise<void>((resolve, reject) => {
        server.once("error", reject);
        server.listen(port, "127.0.0.1", () => {
          server.off("error", reject);
          resolve();
        });
      });
      return port;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "EADDRINUSE") throw error;
    }
  }
  throw new Error("No free 9xxx port on 127.0.0.1");
}

function readBody(request: IncomingMessage): Promise<string> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    request.on("data", (chunk: Buffer) => chunks.push(chunk));
    request.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    request.on("error", reject);
  });
}

/** Records each POST /read body and answers the way the shipped title/content/error mapping expects. */
function startReader(received: unknown[]): Server {
  return createServer((request: IncomingMessage, response: ServerResponse) => {
    void (async () => {
      const body = await readBody(request);
      received.push(JSON.parse(body));
      response.writeHead(200, { "content-type": "application/json" });
      response.end(JSON.stringify({ title: "Stub title", text: READER_TEXT }));
    })();
  });
}

/** Refuses every request and CONNECT, so the package's direct page attempt never leaves the stub. */
function startRefusingProxy(seen: string[]): Server {
  const server = createServer((request, response) => {
    seen.push(`${request.method} ${request.url}`);
    request.resume();
    response.writeHead(503, { "content-type": "text/plain" });
    response.end("stub proxy refuses direct page requests");
  });
  server.on("connect", (request: IncomingMessage, socket) => {
    seen.push(`CONNECT ${request.url}`);
    socket.end("HTTP/1.1 503 Service Unavailable\r\n\r\n");
  });
  return server;
}

function close(server: Server): Promise<void> {
  if (!server.listening) return Promise.resolve();
  return new Promise((resolve, reject) => {
    server.close((error) => (error ? reject(error) : resolve()));
  });
}

/** A permissive stand-in for pi's UI and API objects: any method call returns undefined. */
function stubObject(): unknown {
  const stub: unknown = new Proxy(() => undefined, {
    get: (_target, property) => (property === "then" ? undefined : stub),
    apply: () => undefined,
  });
  return stub;
}

test(
  "real pi-web-access 0.49.0: fetch_content loads the shipped web config and reaches the Caravan reader",
  { skip: SKIP_REASON },
  async () => {
    const installDir = process.env.FIS_PI_WEB_ACCESS_DIR as string;
    const pkgRoot = join(installDir, "node_modules", "pi-web-access");
    const version = (
      JSON.parse(readFileSync(join(pkgRoot, "package.json"), "utf8")) as { version: string }
    ).version;
    assert.equal(version, "0.49.0");

    const baseConfigPath = process.env.FIS_WEB_SEARCH_CONFIG ?? SHIPPED_CONFIG;
    const readerRequests: unknown[] = [];
    const proxyRequests: string[] = [];
    const reader = startReader(readerRequests);
    const proxy = startRefusingProxy(proxyRequests);
    const configDir = mkdtempSync(join(tmpdir(), "fis300-pwa-config-"));
    try {
      const readerPort = await listenOnFreeTestPort(reader);
      const proxyPort = await listenOnFreeTestPort(proxy);
      const base = readFileSync(baseConfigPath, "utf8").replaceAll(
        SHIPPED_READER_URL,
        `http://127.0.0.1:${readerPort}/read`,
      );
      const overlaid = {
        ...(JSON.parse(base) as Record<string, unknown>),
        proxy: `http://127.0.0.1:${proxyPort}`,
        ssrf: { trustEnvProxy: true },
      };
      writeFileSync(join(configDir, "web-search.json"), JSON.stringify(overlaid, null, 2));

      // The package reads its config path when it is first imported, so the variable must be set first.
      process.env.PI_CODING_AGENT_DIR = configDir;
      const entry = (await import(pathToFileURL(join(pkgRoot, "dist", "index.js")).href)) as {
        default: (pi: unknown) => void;
      };

      const tools = new Map<string, { execute: (...args: unknown[]) => Promise<unknown> }>();
      const pi = new Proxy({} as Record<string, unknown>, {
        get(_target, property) {
          if (property === "registerTool") {
            return (tool: { name: string; execute: (...args: unknown[]) => Promise<unknown> }) => {
              tools.set(tool.name, tool);
            };
          }
          if (property === "getAllTools" || property === "getActiveTools") return () => [];
          return () => undefined;
        },
      });
      entry.default(pi);
      const fetchContent = tools.get("fetch_content");
      assert.ok(fetchContent, "the package registers fetch_content");

      const result = await fetchContent.execute("fis300-c6", { url: LINK }, undefined, undefined, {
        cwd: configDir,
        hasUI: false,
        ui: stubObject(),
      });

      assert.ok(proxyRequests.length > 0, "the direct page attempt went through the stub proxy");
      assert.deepEqual(readerRequests, [{ url: LINK }]);
      assert.match(JSON.stringify(result), /Stub Caravan reader text/);
    } finally {
      await close(reader);
      await close(proxy);
      rmSync(configDir, { recursive: true, force: true });
    }
  },
);

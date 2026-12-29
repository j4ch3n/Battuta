import type { AddressInfo } from "node:net";
import { fileURLToPath } from "node:url";
import { loadCaravanConfig } from "./config.ts";
import { readLink } from "./dispatch.ts";
import { createCaravanServer, LISTEN_PORT, listenOnLoopback } from "./server.ts";
import { createRedactor } from "./redact.ts";
import { readProxyUrl, createProxiedFetch } from "./proxy.ts";
import { defaultRegistry } from "./registry.ts";

/** The site map at the repository root, next to the bot configuration. */
export const DEFAULT_CONFIG_PATH = fileURLToPath(
  new URL("../../config/battuta-caravan.yaml", import.meta.url),
);

export interface StartOptions {
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly configPath?: string;
  /** Defaults to 8909. Tests pass 0 so they never bind the fixed port. */
  readonly port?: number;
  readonly log?: (line: string) => void;
}

export interface RunningCaravan {
  readonly port: number;
  close(): Promise<void>;
}

/**
 * Starts the base host: reads the proxy URL (required), builds the proxied fetch, loads the site
 * map, and listens on loopback. Any failure rejects before the listener opens.
 */
export async function startCaravan(options: StartOptions): Promise<RunningCaravan> {
  const proxyUrl = readProxyUrl(options.env);
  const redact = createRedactor([proxyUrl]);
  const config = loadCaravanConfig(
    options.configPath ?? DEFAULT_CONFIG_PATH,
    defaultRegistry(),
    (siteHosts) => createProxiedFetch(proxyUrl, { redirectHosts: siteHosts }),
  );
  const server = createCaravanServer({
    read: (link) => readLink(link, config),
    redact,
    log: options.log ?? ((line) => console.error(line)),
  });
  await listenOnLoopback(server, options.port ?? LISTEN_PORT);
  const { port } = server.address() as AddressInfo;
  return {
    port,
    close: () =>
      new Promise((resolve, reject) => {
        server.close((error) => (error ? reject(error) : resolve()));
      }),
  };
}

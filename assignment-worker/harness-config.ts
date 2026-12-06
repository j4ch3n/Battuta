import { readFileSync } from "node:fs";
import { join } from "node:path";

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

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

import { constants, existsSync } from "node:fs";
import { lstat, open } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";

function cacheRoot() {
  if (process.env.PI_WEB_ACCESS_CACHE_ROOT) return process.env.PI_WEB_ACCESS_CACHE_ROOT;
  if (process.env.PI_CODING_AGENT_DIR) return process.env.PI_CODING_AGENT_DIR;
  const preferred = process.env.XDG_CONFIG_HOME
    ? join(process.env.XDG_CONFIG_HOME, "pi")
    : join(homedir(), ".pi", "agent");
  const legacy = join(homedir(), ".pi");
  if (existsSync(join(preferred, "web-search.json"))) return preferred;
  return existsSync(join(legacy, "web-search.json")) ? legacy : preferred;
}

/** pi-web-access 0.48.0 caches fetched originals before generating answer-mode output. */
export async function cachedOriginalPages(id: unknown, signal: AbortSignal): Promise<unknown[]> {
  if (typeof id !== "string" || !/^[A-Za-z0-9_-]{1,256}$/.test(id)) return [];
  signal.throwIfAborted();
  const directory = join(cacheRoot(), "web-search-cache");
  const stat = await lstat(directory);
  if (!stat.isDirectory() || stat.isSymbolicLink()) return [];
  const path = join(directory, `${id}.json`);
  if (!(await lstat(path)).isFile()) return [];
  const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await file.stat();
    if (!stat.isFile() || stat.size > 128 * 1024 * 1024) return [];
    const buffer = Buffer.alloc(stat.size + 1);
    let size = 0;
    while (size < buffer.length) {
      signal.throwIfAborted();
      const { bytesRead } = await file.read(buffer, size, buffer.length - size);
      if (!bytesRead) break;
      size += bytesRead;
    }
    if (size !== stat.size) return [];
    const value = JSON.parse(buffer.subarray(0, size).toString("utf8")) as {
      id?: unknown;
      type?: unknown;
      urls?: unknown;
    } | null;
    return value?.id === id && value.type === "fetch" && Array.isArray(value.urls)
      ? (value.urls as unknown[])
      : [];
  } finally {
    await file.close();
  }
}

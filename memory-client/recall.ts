import { MemoryError, type MemoryApi } from "./mcp-client.ts";
import { curate, type ModelRunner, type RecentMessage } from "./curator.ts";
import { redact } from "./privacy.ts";
export { NO_MEMORY } from "./curator.ts";

export function failureReason(error: unknown): string {
  if (error instanceof MemoryError)
    return `the memory service reported ${/^[a-z_]{1,50}$/.test(error.code) ? error.code : "an error"}`;
  if (error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError"))
    return "the memory lookup timed out";
  if (error instanceof TypeError) return "the memory service is not reachable";
  return "the memory service returned an unexpected response";
}

export async function runRecall(
  client: MemoryApi,
  query: string,
  signal: AbortSignal,
  runner?: ModelRunner,
  recent: RecentMessage[] = [],
): Promise<string> {
  try {
    const data = await client.call(
      "memory_recall",
      { query: redact(query).slice(0, 2000), limit: 8 },
      signal,
    );
    signal.throwIfAborted();
    return await curate(data, query, recent, signal, runner);
  } catch (error) {
    return `Memory unavailable: ${failureReason(error)}. Continue without it and tell the owner if it matters.`;
  }
}

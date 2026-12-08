import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { runSparkExploration, type PassedResult } from "./explore.ts";
import { startSparkLocalApi, type TriggerRequest } from "./local-api.ts";
import { clearPendingAnnealing } from "./seeds.ts";
import { collectSparkSnapshot } from "./session.ts";
import { runSparkTriage } from "./triage.ts";

export async function triggerSpark(
  request: TriggerRequest,
  entries: readonly unknown[],
  cursor: string | null,
  signal: AbortSignal,
  handoff: (result: PassedResult, seedId: string) => void = () => {},
): Promise<void> {
  if (request.mode === "explore") return runSparkExploration(signal, handoff);
  const index = entries.findIndex(
    (entry) => (entry as { id?: unknown })?.id === request.observedCursor,
  );
  if (index < 0) throw new Error("Observed cursor is no longer in the branch");
  const bounded = entries.slice(0, index + 1);
  if (cursor !== null && !bounded.some((entry) => (entry as { id?: unknown })?.id === cursor))
    throw new Error("Acknowledged cursor is no longer in the branch");
  const snapshot = collectSparkSnapshot(bounded, cursor, Date.now());
  if (snapshot.unprocessedTruncated) throw new Error("Unprocessed owner turns exceed snapshot");
  await runSparkTriage(snapshot, request.categories, signal);
}

export default function spark(
  pi: ExtensionAPI,
  trigger?: (request: TriggerRequest) => Promise<void>,
) {
  if (process.env.AGENT_ROLE !== "cos") return;
  let close: (() => Promise<void>) | undefined;
  let deactivate: (() => void) | undefined;
  let seenOwnerIds = new Set<string>();
  pi.on("session_start", async (_event, ctx) => {
    deactivate?.();
    await close?.();
    close = undefined;
    const token = process.env.SPARK_LOCAL_TOKEN;
    if (!token) throw new Error("SPARK_LOCAL_TOKEN is required");
    const branch = () => ctx.sessionManager.getBranch();
    seenOwnerIds = new Set(
      branch()
        .filter((entry) => entry.type === "message" && entry.message.role === "user")
        .map((entry) => entry.id),
    );
    const saved = [...branch()]
      .reverse()
      .find((entry) => entry.type === "custom" && entry.customType === "spark-cursor");
    const data =
      saved?.type === "custom" ? (saved.data as { cursor?: unknown } | undefined) : undefined;
    let cursor = typeof data?.cursor === "string" ? data.cursor : null;
    let active = true;
    const controller = new AbortController();
    deactivate = () => {
      active = false;
      controller.abort();
    };
    const server = await startSparkLocalApi({
      port: 8907,
      token,
      snapshot: () => collectSparkSnapshot(branch(), cursor, Date.now()),
      ack: (next) => {
        if (!active) return;
        const entries = branch();
        const nextIndex = entries.findIndex((entry) => entry.id === next);
        const currentIndex = entries.findIndex((entry) => entry.id === cursor);
        if (nextIndex < 0 || nextIndex < currentIndex) return;
        cursor = next;
        pi.appendEntry("spark-cursor", { cursor });
      },
      trigger:
        trigger ??
        ((request) =>
          triggerSpark(request, branch(), cursor, controller.signal, (result, seedId) => {
            if (!active) return;
            pi.sendMessage(
              {
                customType: "spark-finding",
                content: `Private Spark exploration: ${JSON.stringify({ ...result, seedId })}\nDecide whether this is worth sharing with the owner. Do not expose Spark's internal metadata.`,
                display: false,
                details: { ...result, seedId },
              },
              { triggerTurn: true, deliverAs: "followUp" },
            );
          })),
    });
    close = server.close;
  });
  pi.on("context", async (_event, ctx) => {
    const owners = ctx.sessionManager
      .getBranch()
      .filter((entry) => entry.type === "message" && entry.message.role === "user");
    if (owners.some((entry) => !seenOwnerIds.has(entry.id))) {
      for (const entry of owners) seenOwnerIds.add(entry.id);
      void clearPendingAnnealing().catch(() => {});
    }
  });
  pi.on("session_shutdown", async () => {
    deactivate?.();
    await close?.();
    close = undefined;
  });
}

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { startSparkLocalApi, type TriggerRequest } from "./local-api.ts";
import { collectSparkSnapshot } from "./session.ts";

export default function spark(
  pi: ExtensionAPI,
  trigger: (request: TriggerRequest) => Promise<void> = async () => {
    throw new Error("Spark worker is not configured");
  },
) {
  if (process.env.AGENT_ROLE !== "cos") return;
  let close: (() => Promise<void>) | undefined;
  let deactivate: (() => void) | undefined;
  pi.on("session_start", async (_event, ctx) => {
    deactivate?.();
    await close?.();
    close = undefined;
    const token = process.env.SPARK_LOCAL_TOKEN;
    if (!token) throw new Error("SPARK_LOCAL_TOKEN is required");
    const branch = () => ctx.sessionManager.getBranch();
    const saved = [...branch()]
      .reverse()
      .find((entry) => entry.type === "custom" && entry.customType === "spark-cursor");
    const data =
      saved?.type === "custom" ? (saved.data as { cursor?: unknown } | undefined) : undefined;
    let cursor = typeof data?.cursor === "string" ? data.cursor : null;
    let active = true;
    deactivate = () => {
      active = false;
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
      trigger,
    });
    close = server.close;
  });
  pi.on("session_shutdown", async () => {
    deactivate?.();
    await close?.();
    close = undefined;
  });
}

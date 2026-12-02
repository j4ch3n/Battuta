import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { readFile, rm, writeFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { Type } from "typebox";
import { z } from "zod";
import { extractConversation, windowStart } from "./conversation-extract.ts";
import { failureReason } from "./recall.ts";
import { MemoryClient, type MemoryApi } from "./mcp-client.ts";

const POLL_MS = 10_000;
export const DREAM_LOCK = "/tmp/battuta-memory-dream.lock";

const stateSchema = z.object({
  status: z.enum(["idle", "running", "succeeded", "failed"]),
  step: z.string().nullish(),
  started_at: z.string().nullish(),
  finished_at: z.string().nullish(),
  last_success_at: z.string().nullish(),
  error: z.string().nullish(),
  report: z.record(z.string(), z.unknown()).nullish(),
});
type DreamState = z.infer<typeof stateSchema>;

export interface DreamOptions {
  sessionDir: string;
  signal: AbortSignal;
  pollMs?: number;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
  now?: () => Date;
}

function summary(state: DreamState, uploaded: unknown) {
  const report = state.report ?? {};
  if (state.status === "failed")
    return {
      status: "failed",
      step: (typeof report.failed_step === "string" ? report.failed_step : state.step) ?? undefined,
      error: state.error ?? undefined,
      started_at: state.started_at ?? undefined,
      finished_at: state.finished_at ?? undefined,
      uploaded,
    };
  const distill = (report.distill ?? {}) as Record<string, { batches?: { written?: string[] }[] }>;
  const written = Object.values(distill).flatMap((day) =>
    (day.batches ?? []).flatMap((batch) => batch.written ?? []),
  );
  const consolidate =
    (report.consolidate as
      | { actions?: number; decisions?: unknown[]; open_proposals?: number; report?: string }
      | null
      | undefined) ?? undefined;
  // A finished run keeps its last step on the service; omit it so success never reads as in progress.
  return {
    status: state.status,
    error: state.error ?? undefined,
    started_at: state.started_at ?? undefined,
    finished_at: state.finished_at ?? undefined,
    uploaded,
    memories_written: written.length,
    consolidation: consolidate && {
      actions: consolidate.actions ?? 0,
      decisions: consolidate.decisions ?? [],
      open_proposals: consolidate.open_proposals ?? 0,
      report: consolidate.report ?? undefined,
    },
    overviews_refreshed: report.overviews ?? [],
  };
}

/** Client side of the dream: extract and upload, then trigger and watch. No model work happens here. */
export async function runDream(client: MemoryApi, options: DreamOptions) {
  const { signal } = options;
  const sleep =
    options.sleep ?? ((ms: number, abort: AbortSignal) => delay(ms, undefined, { signal: abort }));
  const status = async () =>
    stateSchema.parse(await client.call("memory_dream_status", {}, signal));
  const before = await status();
  if (before.status === "running")
    return { status: "already_running", step: before.step ?? undefined };
  const since = windowStart(before.last_success_at, options.now?.() ?? new Date());
  const ndjson = await extractConversation(options.sessionDir, since);
  const uploaded = ndjson ? await client.uploadArchive(ndjson, signal) : { days: {} };
  const started = z
    .object({ status: z.string() })
    .parse(await client.call("memory_dream_start", {}, signal));
  if (started.status === "already_running") return { status: "already_running", uploaded };
  // No deadline: the service marks a dead worker failed, so this ends.
  for (;;) {
    await sleep(options.pollMs ?? POLL_MS, signal);
    const state = await status();
    if (state.status !== "running") return summary(state, uploaded);
  }
}

const reply = (result: Record<string, unknown>, isError = false) => ({
  isError,
  content: [{ type: "text" as const, text: JSON.stringify(result) }],
  details: result,
});

export default function dreamExtension(
  pi: ExtensionAPI,
  client: MemoryApi = new MemoryClient(),
  lockPath = DREAM_LOCK,
  pollMs?: number,
) {
  if (process.env.AGENT_ROLE !== "cos") return;
  let inFlight = false;
  pi.registerTool({
    name: "memory_dream",
    label: "Memory dream",
    description:
      "Start the memory dream in the background: upload recent owner conversation, then let the memory service distill, consolidate and refresh overviews. It returns at once; the result arrives later as a memory-dream message. Call it only for the scheduled dream prompt or when the owner explicitly asks. If it returns lock_found, tell the owner when that lock was taken and ask whether to clear it and rerun; set force_clear_lock only after the owner says yes. Report statuses and counts honestly; never invent a summary.",
    parameters: Type.Object(
      { force_clear_lock: Type.Optional(Type.Boolean()) },
      { additionalProperties: false },
    ),
    async execute(_id, params, _signal, _update, ctx) {
      const note =
        "The dream runs in the background; its result will arrive as a memory-dream message. It has not finished yet.";
      if (inFlight) return reply({ status: "already_running", note });
      try {
        if (params.force_clear_lock) await rm(lockPath, { force: true });
        const lock = { pid: process.pid, started_at: new Date().toISOString() };
        try {
          await writeFile(lockPath, JSON.stringify(lock), { flag: "wx" });
        } catch (error) {
          if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
          const text = await readFile(lockPath, "utf8");
          let found: unknown = text;
          try {
            found = JSON.parse(text);
          } catch {
            // A damaged lock is still reported as found, as raw text.
          }
          return reply({
            status: "lock_found",
            lock: found,
            note: "A dream lock exists that this CoS did not take. Ask the owner whether to clear it and rerun.",
          });
        }
        inFlight = true;
        ctx.ui.setStatus("memory-dream", "Memory dream running");
        // Not awaited: CoS keeps answering while the dream runs.
        void runDream(client, {
          sessionDir: ctx.sessionManager.getSessionDir(),
          signal: new AbortController().signal,
          pollMs,
        })
          .catch((error: unknown) => ({ status: "failed", error: failureReason(error) }))
          .then(async (result) => {
            await rm(lockPath, { force: true }).catch(() => {});
            inFlight = false;
            try {
              ctx.ui.setStatus(
                "memory-dream",
                `Memory dream ${result.status.replaceAll("_", " ")}`,
              );
              pi.sendMessage(
                {
                  customType: "memory-dream",
                  content: `Memory dream finished: ${JSON.stringify(result)}\nReport this result to the owner honestly, without inventing a summary. Do not request or repeat private dream reflections.`,
                  display: true,
                  details: result,
                },
                { triggerTurn: true, deliverAs: "followUp" },
              );
            } catch (error) {
              console.error("memory dream: result delivery failed", error);
            }
          });
        return reply({ status: "started", note });
      } catch (error) {
        ctx.ui.setStatus("memory-dream", "Memory dream failed");
        return reply({ status: "failed", error: failureReason(error) }, true);
      }
    },
  });
}

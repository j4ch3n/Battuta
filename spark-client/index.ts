import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { runSparkExploration, type PassedResult } from "./explore.ts";
import { sparkActivity } from "./activity.ts";
import { cancelFollowUp, listFollowUps } from "./follow-ups.ts";
import { handoffMessage, scheduleMessage } from "./handoff.ts";
import { sparkLog } from "./log.ts";
import { startSparkLocalApi, type TriggerRequest } from "./local-api.ts";
import {
  clearPendingAnnealing,
  listActiveCuriositySeeds,
  recordProbe,
  updateCuriositySeed,
} from "./seeds.ts";
import type { CuriositySeed } from "./seeds.ts";
import { collectSparkSnapshot } from "./session.ts";
import { runSparkTriage, type ScheduleChange } from "./triage.ts";

export async function triggerSpark(
  request: TriggerRequest,
  entries: readonly unknown[],
  cursor: string | null,
  signal: AbortSignal,
  handoff: (result: PassedResult, seed: CuriositySeed) => void = () => {},
  record: typeof recordProbe = recordProbe,
  notifySchedule: (change: ScheduleChange) => void = () => {},
  escalate: (drillId: string, reason: string) => void = () => {},
): Promise<void> {
  if (request.mode === "explore") return runSparkExploration(signal, handoff, record);
  const index = entries.findIndex(
    (entry) => (entry as { id?: unknown })?.id === request.observedCursor,
  );
  if (index < 0) throw new Error("Observed cursor is no longer in the branch");
  const bounded = entries.slice(0, index + 1);
  if (cursor !== null && !bounded.some((entry) => (entry as { id?: unknown })?.id === cursor))
    throw new Error("Acknowledged cursor is no longer in the branch");
  const snapshot = collectSparkSnapshot(bounded, cursor, Date.now());
  if (snapshot.droppedTurns)
    sparkLog("snapshot_trimmed", { dropped: snapshot.droppedTurns, mode: "triage" });
  const changes = await runSparkTriage(snapshot, request.categories, signal, escalate);
  for (const change of changes) notifySchedule(change);
}

export default function spark(
  pi: ExtensionAPI,
  trigger?: (request: TriggerRequest) => Promise<void>,
) {
  if (process.env.AGENT_ROLE !== "cos") return;
  pi.registerTool({
    name: "update_curiosity_seed",
    label: "Update curiosity seed",
    description:
      "Record owner feedback on a Spark-proposed curiosity seed: engaged when the owner responds to it, retired when the owner dismisses it. Never expose Spark's internal metadata to the owner.",
    parameters: Type.Object(
      {
        seedId: Type.String({ minLength: 1, maxLength: 64 }),
        feedback: Type.Union([Type.Literal("engaged"), Type.Literal("retired")]),
      },
      { additionalProperties: false },
    ),
    async execute(_id, params) {
      await updateCuriositySeed(params.seedId, params.feedback);
      sparkLog("seed_feedback", { seed_id: params.seedId, feedback: params.feedback });
      return { content: [{ type: "text", text: "Recorded" }], details: undefined };
    },
  });
  pi.registerTool({
    name: "list_spark_activity",
    label: "List Spark activity",
    description:
      "List what Spark is following: scheduled check-ins with when they are due, and curiosity topics with when the owner last raised them. Read-only.",
    parameters: Type.Object({}, { additionalProperties: false }),
    async execute() {
      const activity = await sparkActivity(
        { listFollowUps, listActiveSeeds: listActiveCuriositySeeds },
        new Date(),
      );
      return {
        content: [{ type: "text", text: JSON.stringify(activity) }],
        details: undefined,
      };
    },
  });
  pi.registerTool({
    name: "drop_spark_check_in",
    label: "Drop Spark check-in",
    description:
      "Drop one of Spark's scheduled check-ins. Take the jobId from list_spark_activity. Use this for Spark check-ins only; it refuses anything Spark does not own.",
    parameters: Type.Object(
      { jobId: Type.String({ minLength: 1, maxLength: 64 }) },
      { additionalProperties: false },
    ),
    async execute(_id, params) {
      await cancelFollowUp(params.jobId);
      sparkLog("check_in_dropped_by_owner", { job_id: params.jobId });
      return { content: [{ type: "text", text: "Dropped" }], details: undefined };
    },
  });
  let close: (() => Promise<void>) | undefined;
  let deactivate: (() => void) | undefined;
  let seenOwnerIds = new Set<string>();
  let pendingOwnerIds = new Set<string>();
  let needsClear = false;
  let clearing = 0;
  // A failed clear blocks later probes until an owner-context retry succeeds.
  let writes: Promise<void> = Promise.resolve();
  const record: typeof recordProbe = (input) => {
    const prior = writes;
    const result = prior.then(() => recordProbe(input));
    writes = prior.then(() =>
      result.then(
        () => {},
        () => {},
      ),
    );
    void writes.catch(() => {});
    return result;
  };
  pi.on("session_start", async (_event, ctx) => {
    deactivate?.();
    await close?.();
    close = undefined;
    const token = process.env.SPARK_LOCAL_TOKEN;
    if (!token)
      throw new Error(
        "SPARK_LOCAL_TOKEN is required for the CoS Spark extension; set it in the CoS environment (see docs/spark.md).",
      );
    const branch = () => ctx.sessionManager.getBranch();
    seenOwnerIds = new Set(
      branch()
        .filter((entry) => entry.type === "message" && entry.message.role === "user")
        .map((entry) => entry.id),
    );
    pendingOwnerIds = new Set();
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
          triggerSpark(
            request,
            branch(),
            cursor,
            controller.signal,
            (result, seed) => {
              if (!active) return;
              sparkLog("handoff_sent", { seed_id: seed.id, kind: result.kind });
              pi.sendMessage(
                {
                  customType: "spark-finding",
                  content: handoffMessage(result, seed, new Date()),
                  display: false,
                  details: { ...result, seedId: seed.id },
                },
                { triggerTurn: true, deliverAs: "followUp" },
              );
            },
            record,
            (change) => {
              if (!active) return;
              pi.sendMessage(
                {
                  customType: "spark-schedule",
                  content: scheduleMessage(change, new Date()),
                  display: false,
                  details: { kind: change.kind },
                },
                { triggerTurn: false },
              );
            },
            (drillId, reason) => {
              if (!active) return;
              pi.sendMessage(
                {
                  customType: "spark-escalation",
                  content: `Spark could not get drill ${drillId} working (${reason}). Please hand it to Manager to repair; Spark has stopped on it.`,
                  display: false,
                  details: { drillId },
                },
                { triggerTurn: true, deliverAs: "followUp" },
              );
            },
          )),
    });
    close = server.close;
  });
  pi.on("context", (_event, ctx) => {
    const owners = ctx.sessionManager
      .getBranch()
      .filter((entry) => entry.type === "message" && entry.message.role === "user");
    const seen = seenOwnerIds;
    const pending = pendingOwnerIds;
    const fresh = owners.filter((entry) => !seen.has(entry.id) && !pending.has(entry.id));
    if (fresh.length || (needsClear && clearing === 0)) {
      for (const entry of fresh) pending.add(entry.id);
      needsClear = true;
      clearing++;
      writes = writes
        .catch(() => {})
        .then(clearPendingAnnealing)
        .then(() => {
          needsClear = false;
          for (const entry of owners) seen.add(entry.id);
        })
        .catch((error: unknown) => {
          needsClear = true;
          throw error;
        })
        .finally(() => {
          clearing--;
          for (const entry of fresh) pending.delete(entry.id);
        });
      void writes.catch(() => {});
    }
  });
  pi.on("session_shutdown", async () => {
    deactivate?.();
    await close?.();
    close = undefined;
  });
}

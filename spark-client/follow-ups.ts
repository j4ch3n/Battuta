import { createHash } from "node:crypto";
import type { AgentTool } from "@earendil-works/pi-agent-core";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { Type } from "typebox";
import { Value } from "typebox/value";

type Input = { topicKey: string; message: string; runAt: string; sourceCursor: string };
export interface JobRef {
  id: string;
  name: string;
  target_role: string;
  drill_id: string;
  idempotency_key: string;
  status: string;
  params: { event: string; message: string; spark_source_cursor: string };
  schedule: { type: string; run_at: string };
}

const key = (topic: string, cursor: string) =>
  `spark-follow-up-${createHash("sha256")
    .update(JSON.stringify([topic, cursor]))
    .digest("hex")}`;
function timestamp(value: string): string {
  const match = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)$/.exec(
    value,
  );
  if (!match || !Number.isFinite(Date.parse(value))) throw new Error("Invalid aware ISO timestamp");
  const [, y, m, d, h, min, s, zone] = match;
  const date = new Date(Date.UTC(+y, +m - 1, +d));
  if (
    date.getUTCFullYear() !== +y ||
    date.getUTCMonth() + 1 !== +m ||
    date.getUTCDate() !== +d ||
    +h > 23 ||
    +min > 59 ||
    +s > 59 ||
    (zone !== "Z" && (+zone.slice(1, 3) > 23 || +zone.slice(4) > 59))
  )
    throw new Error("Invalid aware ISO timestamp");
  return value;
}
function owned(job: JobRef): boolean {
  return (
    job.target_role === "cos" &&
    job.drill_id === "timed-nudge" &&
    typeof job.params?.event === "string" &&
    !!job.params.event &&
    typeof job.params.spark_source_cursor === "string" &&
    !!job.params.spark_source_cursor &&
    job.name === key(job.params.event, job.params.spark_source_cursor) &&
    job.idempotency_key === job.name
  );
}
async function call(name: string, args: Record<string, unknown>): Promise<any> {
  const client = new Client({ name: "battuta-spark-client", version: "0.1.0" });
  try {
    await client.connect(
      new StreamableHTTPClientTransport(
        new URL(process.env.BATTUTA_HERALD_URL ?? "http://127.0.0.1:8905/mcp"),
      ),
    );
    const result = await client.callTool({ name, arguments: args }, undefined, { timeout: 60_000 });
    const text = Array.isArray(result.content)
      ? result.content.find((item: { type: string }) => item.type === "text")
      : undefined;
    if (result.isError || !text || text.type !== "text") throw new Error("Herald request failed");
    return JSON.parse(text.text);
  } finally {
    await client.close();
  }
}
async function jobs(): Promise<JobRef[]> {
  const result = await call("herald_list_jobs", { target_role: "cos" });
  if (!Array.isArray(result.jobs)) throw new Error("Invalid Herald response");
  return result.jobs;
}
export async function listFollowUps(): Promise<JobRef[]> {
  return (await jobs()).filter(owned);
}
export async function createFollowUp(input: Input): Promise<JobRef> {
  if (!input.topicKey?.trim() || !input.message?.trim() || !input.sourceCursor?.trim())
    throw new Error("Invalid follow-up input");
  timestamp(input.runAt);
  const name = key(input.topicKey, input.sourceCursor);
  const existing = (await jobs()).find((job) => job.idempotency_key === name);
  if (existing) {
    if (!owned(existing)) throw new Error("Follow-up is not owned by Spark");
    return existing;
  }
  const result = await call("herald_create_job", {
    name,
    idempotency_key: name,
    target_role: "cos",
    drill_id: "timed-nudge",
    params: {
      event: input.topicKey,
      message: input.message,
      spark_source_cursor: input.sourceCursor,
    },
    schedule: { type: "once", run_at: input.runAt },
    catchup_policy: "none",
  });
  if (!result.job || !owned(result.job)) throw new Error("Invalid Herald response");
  return result.job;
}
async function requireOwned(id: string): Promise<JobRef> {
  const job = (await jobs()).find((item) => item.id === id);
  if (!job || !owned(job)) throw new Error("Follow-up is not owned by Spark");
  return job;
}
export async function rescheduleFollowUp(jobId: string, runAt: string): Promise<JobRef> {
  timestamp(runAt);
  await requireOwned(jobId);
  const result = await call("herald_update_job", {
    job_id: jobId,
    schedule: { type: "once", run_at: runAt },
  });
  if (!result.job || !owned(result.job)) throw new Error("Invalid Herald response");
  return result.job;
}
export async function cancelFollowUp(jobId: string): Promise<void> {
  await requireOwned(jobId);
  await call("herald_cancel_job", { job_id: jobId });
}
export interface FollowUpTools {
  createFollowUp: typeof createFollowUp;
  listFollowUps: typeof listFollowUps;
  rescheduleFollowUp: typeof rescheduleFollowUp;
  cancelFollowUp: typeof cancelFollowUp;
}
const createParams = Type.Object(
  {
    topicKey: Type.String({ minLength: 1 }),
    message: Type.String({ minLength: 1 }),
    sourceCursor: Type.String({ minLength: 1 }),
    urgency: Type.Union([Type.Literal("high"), Type.Literal("medium"), Type.Literal("low")]),
    ownerTime: Type.String(),
    timezone: Type.String(),
    runAt: Type.Optional(Type.String()),
  },
  { additionalProperties: false },
);
const idParams = Type.Object(
  { jobId: Type.String({ minLength: 1 }) },
  { additionalProperties: false },
);
const updateParams = Type.Object(
  { jobId: Type.String({ minLength: 1 }), runAt: Type.String() },
  { additionalProperties: false },
);
const empty = Type.Object({}, { additionalProperties: false });
const reply = (data: unknown) => ({
  content: [{ type: "text" as const, text: JSON.stringify(data) }],
  details: undefined,
});
export function followUpTriageTools(
  tools: FollowUpTools,
  ownerCursors: readonly string[],
): AgentTool[] {
  return [
    {
      name: "create_follow_up",
      label: "Create follow-up",
      description: "Schedule a Spark follow-up; explicit runAt overrides urgency.",
      parameters: createParams,
      async execute(_id, params) {
        if (!Value.Check(createParams, params) || !ownerCursors.includes(params.sourceCursor))
          throw new Error("Invalid follow-up input");
        let runAt = params.runAt;
        if (runAt === undefined) {
          timestamp(params.ownerTime);
          const temporal = (
            globalThis as unknown as {
              Temporal: {
                Instant: {
                  from(value: string): {
                    toZonedDateTimeISO(zone: string): {
                      add(duration: { days: number }): { toInstant(): { toString(): string } };
                    };
                  };
                };
              };
            }
          ).Temporal;
          runAt = temporal.Instant.from(params.ownerTime)
            .toZonedDateTimeISO(params.timezone)
            .add({ days: { high: 1, medium: 3, low: 7 }[params.urgency] })
            .toInstant()
            .toString();
        }
        timestamp(runAt);
        return reply(
          await tools.createFollowUp({
            topicKey: params.topicKey,
            message: params.message,
            sourceCursor: params.sourceCursor,
            runAt,
          }),
        );
      },
    },
    {
      name: "list_follow_ups",
      label: "List follow-ups",
      description: "List Spark-owned follow-ups.",
      parameters: empty,
      async execute(_id, params) {
        if (!Value.Check(empty, params)) throw new Error("Invalid input");
        return reply(await tools.listFollowUps());
      },
    },
    {
      name: "reschedule_follow_up",
      label: "Reschedule follow-up",
      description: "Reschedule a Spark-owned follow-up.",
      parameters: updateParams,
      async execute(_id, params) {
        if (!Value.Check(updateParams, params)) throw new Error("Invalid input");
        return reply(await tools.rescheduleFollowUp(params.jobId, params.runAt));
      },
    },
    {
      name: "cancel_follow_up",
      label: "Cancel follow-up",
      description: "Cancel a resolved Spark-owned follow-up.",
      parameters: idParams,
      async execute(_id, params) {
        if (!Value.Check(idParams, params)) throw new Error("Invalid input");
        await tools.cancelFollowUp(params.jobId);
        return reply({ cancelled: true });
      },
    },
  ];
}

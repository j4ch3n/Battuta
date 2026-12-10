import { createHash } from "node:crypto";
import type { AgentTool } from "@earendil-works/pi-agent-core";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { Type } from "typebox";
import { Value } from "typebox/value";
import { sparkLog } from "./log.ts";
import { SPARK_DRILL_ID, sparkDrillJobName } from "./drill-ids.ts";
import { topicKey } from "./topic.ts";
import { addCalendarDays, DEFAULT_OWNER_TIMEZONE, resolveTimezone } from "./zone.ts";

// Herald's params are replaced wholesale on update, so every write must carry this marker forward.
export const CREATED_BY = "spark";
const URGENCY_DAYS = { high: 1, medium: 3, low: 7 } as const;

type Input = { topicKey: string; message: string; runAt: string; sourceCursor: string };
export interface JobRef {
  id: string;
  name: string;
  target_role: string;
  drill_id: string;
  idempotency_key: string;
  status: string;
  params: { event: string; message: string; spark_source_cursor: string; created_by?: string };
  schedule: { type: string; run_at: string };
}

// Identity is the normalized topic, so repeated mentions of one topic address one job.
const key = (topic: string) =>
  `spark-follow-up-${createHash("sha256").update(topicKey(topic)).digest("hex")}`;

export function timestamp(value: string): string {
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

// Spark-authored drill jobs are owned by their creator marker and drill id, not by the timed-nudge drill.
export function ownsSparkDrillJob(job: JobRef): boolean {
  return (
    job.target_role === "cos" &&
    SPARK_DRILL_ID.test(job.drill_id) &&
    job.params?.created_by === CREATED_BY &&
    job.params.event === job.drill_id &&
    job.name === sparkDrillJobName(job.drill_id) &&
    job.idempotency_key === job.name
  );
}

function owned(job: JobRef): boolean {
  return (
    ownsSparkDrillJob(job) ||
    (job.target_role === "cos" &&
      job.drill_id === "timed-nudge" &&
      job.params?.created_by === CREATED_BY &&
      typeof job.params.event === "string" &&
      job.params.event.length > 0 &&
      job.name === key(job.params.event) &&
      job.idempotency_key === job.name)
  );
}

interface HeraldReply {
  job?: JobRef;
  jobs?: unknown;
}

export async function call(name: string, args: Record<string, unknown>): Promise<HeraldReply> {
  const client = new Client({ name: "battuta-spark-client", version: "0.1.0" });
  try {
    await client.connect(
      new StreamableHTTPClientTransport(
        new URL(process.env.BATTUTA_HERALD_URL ?? "http://127.0.0.1:8905/mcp"),
      ),
    );
    const result = (await client.callTool({ name, arguments: args }, undefined, {
      timeout: 60_000,
    })) as { content?: { type: string; text?: string }[]; isError?: boolean };
    const text = result.content?.find((item) => item.type === "text")?.text;
    if (result.isError || text === undefined) throw new Error("Herald request failed");
    return JSON.parse(text) as HeraldReply;
  } finally {
    await client.close();
  }
}

async function jobs(): Promise<JobRef[]> {
  const result = await call("herald_list_jobs", { target_role: "cos" });
  if (!Array.isArray(result.jobs)) throw new Error("Invalid Herald response");
  return result.jobs as JobRef[];
}

export async function listFollowUps(): Promise<JobRef[]> {
  return (await jobs()).filter(owned);
}

async function requireOwned(id: string): Promise<JobRef> {
  const job = (await jobs()).find((item) => item.id === id);
  if (!job || !owned(job)) throw new Error("Follow-up is not owned by Spark");
  return job;
}

function assertReArmable(job: JobRef): void {
  if (job.status === "completed" || job.status === "cancelled")
    throw new Error(`Follow-up for this topic is already ${job.status} and cannot be rescheduled`);
}

export async function rescheduleFollowUp(
  jobId: string,
  runAt: string,
  update: { message?: string; sourceCursor?: string } = {},
): Promise<JobRef> {
  timestamp(runAt);
  const existing = await requireOwned(jobId);
  assertReArmable(existing);
  const params = {
    ...existing.params,
    ...(update.message === undefined ? {} : { message: update.message }),
    ...(update.sourceCursor === undefined ? {} : { spark_source_cursor: update.sourceCursor }),
  };
  const result = await call("herald_update_job", {
    job_id: jobId,
    params,
    schedule: { type: "once", run_at: runAt },
  });
  if (!result.job || !owned(result.job)) throw new Error("Invalid Herald response");
  sparkLog("follow_up_rescheduled", { job_id: jobId });
  return result.job;
}

export async function createFollowUp(input: Input): Promise<JobRef> {
  if (!input.topicKey?.trim() || !input.message?.trim() || !input.sourceCursor?.trim())
    throw new Error("Invalid follow-up input");
  timestamp(input.runAt);
  const name = key(input.topicKey);
  const existing = (await jobs()).find((job) => job.idempotency_key === name);
  if (existing) {
    if (!owned(existing)) throw new Error("Follow-up is not owned by Spark");
    if (existing.schedule.run_at === input.runAt && existing.params.message === input.message)
      return existing;
    return rescheduleFollowUp(existing.id, input.runAt, {
      message: input.message,
      sourceCursor: input.sourceCursor,
    });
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
      created_by: CREATED_BY,
    },
    schedule: { type: "once", run_at: input.runAt },
    catchup_policy: "none",
  });
  if (!result.job || !owned(result.job)) throw new Error("Invalid Herald response");
  sparkLog("follow_up_created", { job_id: result.job.id });
  return result.job;
}

// Idempotent: dropping an already cancelled check-in does nothing.
export async function cancelFollowUp(jobId: string): Promise<void> {
  const job = await requireOwned(jobId);
  if (job.status === "cancelled") return;
  await call("herald_cancel_job", { job_id: jobId });
  sparkLog("follow_up_cancelled", { job_id: jobId });
}

export interface FollowUpTools {
  createFollowUp: typeof createFollowUp;
  listFollowUps: typeof listFollowUps;
  rescheduleFollowUp: typeof rescheduleFollowUp;
  cancelFollowUp: typeof cancelFollowUp;
}

const createParams = Type.Object(
  {
    topicKey: Type.String({ minLength: 1, maxLength: 200 }),
    message: Type.String({ minLength: 1, maxLength: 1000 }),
    sourceCursor: Type.String({ minLength: 1, maxLength: 256 }),
    urgency: Type.Union([Type.Literal("high"), Type.Literal("medium"), Type.Literal("low")]),
    timezone: Type.Optional(
      Type.String({
        maxLength: 64,
        description:
          "Owner timezone: Beijing, Paris, London, Turkey, San Francisco, New York, Japan, or an IANA name. Defaults to the owner timezone.",
      }),
    ),
    runAt: Type.Optional(Type.String({ maxLength: 64 })),
  },
  { additionalProperties: false },
);
const idParams = Type.Object(
  { jobId: Type.String({ minLength: 1 }) },
  { additionalProperties: false },
);
const updateParams = Type.Object(
  { jobId: Type.String({ minLength: 1 }), runAt: Type.String({ maxLength: 64 }) },
  { additionalProperties: false },
);
const empty = Type.Object({}, { additionalProperties: false });
const reply = (data: unknown) => ({
  content: [{ type: "text" as const, text: JSON.stringify(data) }],
  details: undefined,
});

// `ownerTimes` maps each fresh owner cursor to that message's timestamp, so inferred times never depend on model input.
export function followUpTriageTools(
  tools: FollowUpTools,
  ownerTimes: ReadonlyMap<string, string | null>,
): AgentTool[] {
  return [
    {
      name: "create_follow_up",
      label: "Create follow-up",
      description: "Schedule a Spark follow-up; explicit runAt overrides urgency.",
      parameters: createParams,
      async execute(_id, params) {
        if (!Value.Check(createParams, params) || !ownerTimes.has(params.sourceCursor))
          throw new Error("Invalid follow-up input");
        if (params.timezone !== undefined) resolveTimezone(params.timezone);
        let runAt = params.runAt;
        if (runAt === undefined) {
          const ownerTime = ownerTimes.get(params.sourceCursor);
          if (!ownerTime) throw new Error("Source owner message has no timestamp; provide runAt");
          const zone = resolveTimezone(
            params.timezone ?? (process.env.HERALD_OWNER_TIMEZONE || DEFAULT_OWNER_TIMEZONE),
          );
          runAt = addCalendarDays(ownerTime, zone, URGENCY_DAYS[params.urgency]);
        }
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

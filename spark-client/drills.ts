import type { AgentTool } from "@earendil-works/pi-agent-core";
import { Type } from "typebox";
import { Value } from "typebox/value";
import { call, CREATED_BY, timestamp } from "./follow-ups.ts";
import { SPARK_DRILL_ID, sparkDrillJobName } from "./drill-ids.ts";
import { messageOf, sparkLog } from "./log.ts";

// Failed attempts for one drill within a triage run before Spark hands it to CoS.
export const MAX_DRILL_ATTEMPTS = 2;

export interface DrillDeps {
  call: typeof call;
  escalate: (drillId: string, reason: string) => void;
}

const drillId = Type.String({ pattern: SPARK_DRILL_ID.source, minLength: 7, maxLength: 60 });
const createParams = Type.Object(
  {
    drillId,
    description: Type.String({ minLength: 1, maxLength: 200 }),
    code: Type.String({ minLength: 1, maxLength: 32_000 }),
    dependencies: Type.Optional(Type.Array(Type.String({ maxLength: 100 }), { maxItems: 10 })),
  },
  { additionalProperties: false },
);
const reviseParams = Type.Object(
  { drillId, code: Type.String({ minLength: 1, maxLength: 32_000 }) },
  { additionalProperties: false },
);
const scheduleParams = Type.Object(
  { drillId, runAt: Type.String({ maxLength: 64 }) },
  { additionalProperties: false },
);
const reply = (data: unknown) => ({
  content: [{ type: "text" as const, text: JSON.stringify(data) }],
  details: undefined,
});

// Failure counts and escalation are per triage run: tools are built once per run.
export function sparkDrillTools(deps: DrillDeps): AgentTool[] {
  const failures = new Map<string, number>();
  const escalated = new Set<string>();

  const fail = (id: string, reason: string): string => {
    const count = (failures.get(id) ?? 0) + 1;
    failures.set(id, count);
    if (count >= MAX_DRILL_ATTEMPTS && !escalated.has(id)) {
      escalated.add(id);
      sparkLog("drill_escalated", { drill_id: id, attempts: count });
      deps.escalate(id, reason);
    }
    return reason;
  };

  // Herald test runs report their outcome in `status`; anything but success counts as a failed attempt.
  const verify = async (id: string, code: string): Promise<string | null> => {
    try {
      await deps.call("herald_drill_update", { drill_id: id, code });
      await deps.call("herald_drill_prepare", { drill_id: id });
      const run = (await deps.call("herald_drill_test", {
        drill_id: id,
        dry_run: true,
        params: {},
        timeout_seconds: 60,
      })) as unknown as { status?: unknown };
      if (run.status !== "succeeded") return fail(id, `test run ${String(run.status)}`);
      return null;
    } catch (error) {
      return fail(id, messageOf(error));
    }
  };

  const refusal = (id: string) =>
    escalated.has(id)
      ? `${id} was handed to CoS after ${MAX_DRILL_ATTEMPTS} failed attempts`
      : null;

  return [
    {
      name: "spark_drill_create",
      label: "Create Spark drill",
      description:
        "Create a small script drill named spark-<slug> with the given code, prepare it and run a dry test. Keep the code to one short drill.py.",
      parameters: createParams,
      async execute(_id, params) {
        if (!Value.Check(createParams, params)) throw new Error("Invalid drill input");
        const blocked = refusal(params.drillId);
        if (blocked) return reply({ ok: false, reason: blocked });
        try {
          await deps.call("herald_drill_init", {
            drill_id: params.drillId,
            kind: "script",
            description: params.description,
            dependencies: params.dependencies ?? null,
          });
        } catch (error) {
          return reply({ ok: false, reason: fail(params.drillId, messageOf(error)) });
        }
        const reason = await verify(params.drillId, params.code);
        sparkLog("drill_created", { drill_id: params.drillId, ok: reason === null });
        return reply(
          reason === null ? { ok: true, drillId: params.drillId } : { ok: false, reason },
        );
      },
    },
    {
      name: "spark_drill_revise",
      label: "Revise Spark drill",
      description: "Replace the code of a spark-<slug> drill, then prepare it and run a dry test.",
      parameters: reviseParams,
      async execute(_id, params) {
        if (!Value.Check(reviseParams, params)) throw new Error("Invalid drill input");
        const blocked = refusal(params.drillId);
        if (blocked) return reply({ ok: false, reason: blocked });
        const reason = await verify(params.drillId, params.code);
        sparkLog("drill_revised", { drill_id: params.drillId, ok: reason === null });
        return reply(
          reason === null ? { ok: true, drillId: params.drillId } : { ok: false, reason },
        );
      },
    },
    {
      name: "spark_drill_schedule",
      label: "Schedule Spark drill",
      description:
        "Schedule a prepared spark-<slug> drill once at an aware ISO time. Recurring schedules are not available to Spark.",
      parameters: scheduleParams,
      async execute(_id, params) {
        if (!Value.Check(scheduleParams, params)) throw new Error("Invalid drill input");
        const runAt = timestamp(params.runAt);
        const name = sparkDrillJobName(params.drillId);
        const result = await deps.call("herald_create_job", {
          name,
          idempotency_key: name,
          target_role: "cos",
          drill_id: params.drillId,
          params: { event: params.drillId, created_by: CREATED_BY },
          schedule: { type: "once", run_at: runAt },
          catchup_policy: "none",
        });
        sparkLog("drill_scheduled", { drill_id: params.drillId });
        return reply({ ok: true, job: result.job?.id ?? null, runAt });
      },
    },
  ];
}

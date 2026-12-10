import { describe, expect, it, vi } from "vitest";
import type { AgentTool } from "@earendil-works/pi-agent-core";
import { MAX_DRILL_ATTEMPTS, sparkDrillTools } from "../drills.ts";
import { call, ownsSparkDrillJob, type JobRef } from "../follow-ups.ts";
import { sparkDrillJobName } from "../drill-ids.ts";

type Call = [string, Record<string, unknown>];

const textOf = (result: { content: unknown[] }): string =>
  (result.content[0] as { text: string }).text;

type Reply = Awaited<ReturnType<typeof call>>;

function setup(outcome: (name: string) => unknown = () => ({})) {
  const calls: Call[] = [];
  const escalate = vi.fn();
  const deps = {
    call: vi.fn((name: string, args: Record<string, unknown>) => {
      calls.push([name, args]);
      return Promise.resolve(outcome(name) as Reply);
    }),
    escalate,
  };
  const tools = sparkDrillTools(deps);
  const tool = (name: string): AgentTool => tools.find((item) => item.name === name) as AgentTool;
  const run = (name: string, params: unknown) => tool(name).execute("id", params, undefined);
  return { calls, escalate, run };
}

const okDrill = (name: string) => (name === "herald_drill_test" ? { status: "succeeded" } : {});
const failedDrill = (name: string) => (name === "herald_drill_test" ? { status: "failed" } : {});
const create = { drillId: "spark-gh-build", description: "Check build status", code: "print('x')" };

describe("spark drill tools", () => {
  it("creates, prepares and dry-runs a Spark drill", async () => {
    const { calls, run } = setup(okDrill);
    const result = await run("spark_drill_create", create);
    expect(JSON.parse(textOf(result))).toEqual({ ok: true, drillId: "spark-gh-build" });
    expect(calls.map(([name]) => name)).toEqual([
      "herald_drill_init",
      "herald_drill_update",
      "herald_drill_prepare",
      "herald_drill_test",
    ]);
    expect(calls[3][1]).toMatchObject({ dry_run: true });
  });

  it.each([
    ["missing prefix", "gh-build"],
    ["uppercase", "spark-GH"],
    ["too short", "spark-"],
    ["path-like", "spark-../x"],
  ])("refuses drill ids with %s without calling Herald", async (_label, drillId) => {
    const { calls, run } = setup();
    await expect(run("spark_drill_create", { ...create, drillId })).rejects.toThrow();
    expect(calls).toEqual([]);
  });

  it("counts a non-succeeded test run as a failed attempt", async () => {
    const { run } = setup(failedDrill);
    const result = await run("spark_drill_create", create);
    expect(JSON.parse(textOf(result))).toMatchObject({ ok: false, reason: "test run failed" });
  });

  it("escalates once after the attempt limit and then refuses without calling Herald", async () => {
    const { calls, escalate, run } = setup((name) => {
      if (name === "herald_drill_prepare") throw new Error("Herald request failed");
      return {};
    });
    for (let i = 0; i < MAX_DRILL_ATTEMPTS; i++)
      await run("spark_drill_revise", { drillId: "spark-gh-build", code: "x" });
    expect(escalate).toHaveBeenCalledTimes(1);
    expect(escalate).toHaveBeenCalledWith("spark-gh-build", "Herald request failed");
    const before = calls.length;
    const refused = await run("spark_drill_revise", { drillId: "spark-gh-build", code: "x" });
    expect(JSON.parse(textOf(refused))).toMatchObject({ ok: false });
    expect(calls.length).toBe(before);
    expect(escalate).toHaveBeenCalledTimes(1);
  });

  it("never passes drill code into the escalation", async () => {
    const secret = "SECRET_CODE_LINE";
    const { escalate, run } = setup((name) => {
      if (name === "herald_drill_update") throw new Error("bad update");
      return {};
    });
    for (let i = 0; i < MAX_DRILL_ATTEMPTS; i++)
      await run("spark_drill_revise", { drillId: "spark-gh-build", code: secret });
    expect(JSON.stringify(escalate.mock.calls)).not.toContain(secret);
  });

  it("schedules a prepared Spark drill once with the Spark creator marker", async () => {
    const { calls, run } = setup(() => ({ job: { id: "job-1" } }));
    await run("spark_drill_schedule", {
      drillId: "spark-gh-build",
      runAt: "2026-12-11T09:00:00+00:00",
    });
    const [name, args] = calls[0];
    expect(name).toBe("herald_create_job");
    expect(args).toMatchObject({
      name: sparkDrillJobName("spark-gh-build"),
      drill_id: "spark-gh-build",
      target_role: "cos",
      params: { event: "spark-gh-build", created_by: "spark" },
      schedule: { type: "once", run_at: "2026-12-11T09:00:00+00:00" },
    });
  });

  it.each(["2026-12-11T09:00:00", "not a time"])("rejects schedule time %s", async (runAt) => {
    const { calls, run } = setup();
    await expect(
      run("spark_drill_schedule", { drillId: "spark-gh-build", runAt }),
    ).rejects.toThrow();
    expect(calls).toEqual([]);
  });
});

const job = (overrides: Partial<JobRef> & { params?: Partial<JobRef["params"]> } = {}): JobRef => {
  const base: JobRef = {
    id: "j",
    name: sparkDrillJobName("spark-gh-build"),
    target_role: "cos",
    drill_id: "spark-gh-build",
    idempotency_key: sparkDrillJobName("spark-gh-build"),
    status: "scheduled",
    params: { event: "spark-gh-build", message: "", spark_source_cursor: "", created_by: "spark" },
    schedule: { type: "once", run_at: "2026-12-11T09:00:00+00:00" },
  };
  return { ...base, ...overrides, params: { ...base.params, ...overrides.params } };
};

describe("Spark drill job ownership", () => {
  it.each([
    ["Spark-created drill job", job(), true],
    ["created by another bot", job({ params: { created_by: "manager" } as never }), false],
    ["drill id without spark prefix", job({ drill_id: "gh-build" }), false],
    ["renamed job", job({ name: "other" }), false],
    [
      "Manager-owned drill job with no marker",
      job({ params: { created_by: undefined } as never }),
      false,
    ],
  ])("%s", (_label, candidate, expected) => {
    expect(ownsSparkDrillJob(candidate)).toBe(expected);
  });
});

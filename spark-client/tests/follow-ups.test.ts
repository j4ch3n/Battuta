import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  createFollowUp,
  listFollowUps,
  rescheduleFollowUp,
  cancelFollowUp,
  followUpTriageTools,
} from "../follow-ups.ts";

const { call } = vi.hoisted(() => ({ call: vi.fn() }));
vi.mock("@modelcontextprotocol/sdk/client/index.js", () => ({
  Client: class {
    connect() {}
    close() {}
    callTool(input: unknown) {
      return call(input);
    }
  },
}));
vi.mock("@modelcontextprotocol/sdk/client/streamableHttp.js", () => ({
  StreamableHTTPClientTransport: class {},
}));

const input = {
  topicKey: "project",
  message: "check progress",
  runAt: "2026-12-10T10:00:00Z",
  sourceCursor: "turn-1",
};
let jobs: Record<string, any>[];
beforeEach(() => {
  jobs = [];
  call.mockReset();
  call.mockImplementation(async ({ name, arguments: args }) => {
    let data: unknown;
    if (name === "herald_list_jobs") data = { jobs };
    if (name === "herald_create_job") {
      let job = jobs.find((j) => j.idempotency_key === args.idempotency_key);
      if (!job) {
        job = { ...args, id: "job-1", status: "active" };
        jobs.push(job!);
      }
      data = { action: job!.status === "completed" ? "skipped" : "created", job };
    }
    if (name === "herald_update_job") {
      const job = jobs.find((j) => j.id === args.job_id)!;
      Object.assign(job, { schedule: args.schedule });
      data = { job };
    }
    if (name === "herald_cancel_job") {
      const job = jobs.find((j) => j.id === args.job_id)!;
      job.status = "cancelled";
      data = { job };
    }
    return { content: [{ type: "text", text: JSON.stringify(data) }] };
  });
});

describe("Spark Herald follow-ups", () => {
  it("creates a stable one-shot and replays without duplicating even after completion", async () => {
    const first = await createFollowUp(input);
    await createFollowUp(input);
    expect(jobs).toHaveLength(1);
    expect(jobs[0]).toMatchObject({
      name: expect.stringMatching(/^spark-follow-up-[a-f0-9]+$/),
      target_role: "cos",
      drill_id: "timed-nudge",
      catchup_policy: "none",
      schedule: { type: "once", run_at: input.runAt },
      params: { message: input.message },
    });
    expect(jobs[0].idempotency_key).toBe(jobs[0].name);
    jobs[0].status = "completed";
    expect(await createFollowUp(input)).toEqual(
      expect.objectContaining({ id: first.id, status: "completed" }),
    );
    expect(jobs).toHaveLength(1);
  });
  it("recovers the saved job when the create response is lost", async () => {
    const handle = call.getMockImplementation()!;
    call.mockImplementation(async (request) => {
      const result = await handle(request);
      if (request.name === "herald_create_job") throw new Error("response lost");
      return result;
    });

    await expect(createFollowUp(input)).rejects.toThrow("response lost");
    expect(jobs).toHaveLength(1);
    expect(await createFollowUp(input)).toEqual(jobs[0]);
    expect(
      call.mock.calls.filter(([request]) => request.name === "herald_create_job"),
    ).toHaveLength(1);
  });
  it.each(["bad", "2026-02-30T10:00:00Z", "2026-12-10T10:00:00"])(
    "rejects invalid timestamps %s",
    async (runAt) => {
      await expect(createFollowUp({ ...input, runAt })).rejects.toThrow();
      expect(call).not.toHaveBeenCalled();
    },
  );
  it("reschedules and cancels only owned jobs", async () => {
    const job = await createFollowUp(input);
    await rescheduleFollowUp(job.id, "2026-12-11T10:00:00Z");
    expect(jobs[0].schedule.run_at).toBe("2026-12-11T10:00:00Z");
    await cancelFollowUp(job.id);
    expect(jobs[0].status).toBe("cancelled");
    jobs.push(
      { id: "manual", name: "manual", target_role: "cos", drill_id: "timed-nudge" },
      { id: "other", name: "other", target_role: "manager", drill_id: "timed-nudge" },
    );
    await expect(rescheduleFollowUp("manual", input.runAt)).rejects.toThrow();
    await expect(cancelFollowUp("other")).rejects.toThrow();
    expect(await listFollowUps()).toHaveLength(1);
  });
  it("allows a fresh owner mention after a completed follow-up", async () => {
    await createFollowUp(input);
    jobs[0].status = "completed";
    await createFollowUp({ ...input, sourceCursor: "turn-2" });
    expect(jobs).toHaveLength(2);
  });
  it.each([
    ["high", 1],
    ["medium", 3],
    ["low", 7],
  ] as const)("infers %s urgency as %i calendar days", async (urgency, days) => {
    const create = vi.fn().mockResolvedValue({ id: "1" });
    const tools = followUpTriageTools({
      createFollowUp: create,
      listFollowUps,
      rescheduleFollowUp,
      cancelFollowUp,
    });
    const tool = tools.find((t) => t.name === "create_follow_up")!;
    await tool.execute("1", {
      topicKey: "p",
      message: "m",
      sourceCursor: "c",
      urgency,
      ownerTime: "2026-03-07T12:00:00-05:00",
      timezone: "America/New_York",
    });
    expect(Date.parse(create.mock.calls[0][0].runAt)).toBe(
      Date.parse(`2026-03-${String(7 + days).padStart(2, "0")}T12:00:00-04:00`),
    );
  });
  it("uses explicit owner time over urgency", async () => {
    const create = vi.fn().mockResolvedValue({ id: "1" });
    const tool = followUpTriageTools({
      createFollowUp: create,
      listFollowUps,
      rescheduleFollowUp,
      cancelFollowUp,
    }).find((t) => t.name === "create_follow_up")!;
    await tool.execute("1", {
      topicKey: "p",
      message: "m",
      sourceCursor: "c",
      urgency: "high",
      ownerTime: "2026-03-07T12:00:00-05:00",
      timezone: "America/New_York",
      runAt: input.runAt,
    });
    expect(create.mock.calls[0][0].runAt).toBe(input.runAt);
  });
});

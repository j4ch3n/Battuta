import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  createFollowUp,
  listFollowUps,
  rescheduleFollowUp,
  cancelFollowUp,
  followUpTriageTools,
  type JobRef,
} from "../follow-ups.ts";

interface Job {
  id: string;
  name: string;
  target_role: string;
  drill_id: string;
  idempotency_key: string;
  status: string;
  params: { event?: string; message?: string; spark_source_cursor?: string; created_by?: string };
  schedule: { type?: string; run_at: string };
  catchup_policy?: string;
}
interface HeraldArgs {
  name?: string;
  idempotency_key?: string;
  target_role?: string;
  drill_id?: string;
  params?: Job["params"];
  schedule?: Job["schedule"];
  catchup_policy?: string;
  job_id?: string;
}
interface HeraldCall {
  name: string;
  arguments: HeraldArgs;
}

const { call } = vi.hoisted(() => ({
  call: vi.fn<(request: HeraldCall) => Promise<{ content: { type: string; text: string }[] }>>(),
}));
vi.mock("@modelcontextprotocol/sdk/client/index.js", () => ({
  Client: class {
    connect() {
      return Promise.resolve();
    }
    close() {
      return Promise.resolve();
    }
    callTool(input: HeraldCall) {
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
let jobs: Job[];
const reply = (data: unknown) => ({ content: [{ type: "text", text: JSON.stringify(data) }] });

beforeEach(() => {
  jobs = [];
  call.mockReset();
  call.mockImplementation(({ name, arguments: args }) => {
    if (name === "herald_list_jobs") return Promise.resolve(reply({ jobs }));
    if (name === "herald_create_job") {
      let job = jobs.find((j) => j.idempotency_key === args.idempotency_key);
      if (!job) {
        job = {
          ...(args as Omit<Job, "id" | "status">),
          id: `job-${jobs.length + 1}`,
          status: "active",
        };
        jobs.push(job);
      }
      return Promise.resolve(
        reply({ action: job.status === "completed" ? "skipped" : "created", job }),
      );
    }
    if (name === "herald_update_job") {
      const job = jobs.find((j) => j.id === args.job_id);
      if (!job) throw new Error("job not found");
      // Herald replaces params wholesale, so the stub must too.
      Object.assign(job, { schedule: args.schedule, params: args.params ?? job.params });
      return Promise.resolve(reply({ job }));
    }
    if (name === "herald_cancel_job") {
      const job = jobs.find((j) => j.id === args.job_id);
      if (!job) throw new Error("job not found");
      job.status = "cancelled";
      return Promise.resolve(reply({ job }));
    }
    return Promise.resolve(reply({}));
  });
});

const tools = (
  ownerTimes: Map<string, string | null>,
  create = vi.fn<(input: unknown) => Promise<JobRef>>(),
) =>
  followUpTriageTools(
    {
      createFollowUp: create,
      listFollowUps,
      rescheduleFollowUp,
      cancelFollowUp,
    },
    ownerTimes,
  );

const toolNamed = (list: ReturnType<typeof tools>, name: string) => {
  const tool = list.find((item) => item.name === name);
  if (!tool) throw new Error(`Tool ${name} was not exposed`);
  return tool;
};

describe("Spark Herald follow-ups", () => {
  it("creates a stable one-shot owned by Spark and replays without duplicating", async () => {
    const first = await createFollowUp(input);
    await createFollowUp(input);
    expect(jobs).toHaveLength(1);
    expect(jobs[0].name).toMatch(/^spark-follow-up-[a-f0-9]+$/);
    expect(jobs[0]).toMatchObject({
      target_role: "cos",
      drill_id: "timed-nudge",
      catchup_policy: "none",
      schedule: { type: "once", run_at: input.runAt },
      params: { message: input.message, created_by: "spark" },
    });
    expect(jobs[0].idempotency_key).toBe(jobs[0].name);
    expect(first.id).toBe(jobs[0].id);
  });

  it("keys identity on the normalized topic so repeated mentions reschedule one job", async () => {
    await createFollowUp(input);
    await createFollowUp({
      ...input,
      topicKey: "  PROJECT. ",
      runAt: "2026-12-12T10:00:00Z",
      message: "new date",
      sourceCursor: "turn-2",
    });
    expect(jobs).toHaveLength(1);
    expect(jobs[0].schedule.run_at).toBe("2026-12-12T10:00:00Z");
    expect(jobs[0].params).toMatchObject({
      message: "new date",
      spark_source_cursor: "turn-2",
      created_by: "spark",
    });
  });

  it("keeps different topics as separate jobs", async () => {
    await createFollowUp(input);
    await createFollowUp({ ...input, topicKey: "holiday" });
    expect(jobs).toHaveLength(2);
  });

  it("recovers the saved job when the create response is lost", async () => {
    const handle = call.getMockImplementation();
    if (!handle) throw new Error("no Herald stub");
    call.mockImplementation((request) => {
      if (request.name === "herald_create_job") {
        return handle(request).then(() => {
          throw new Error("response lost");
        });
      }
      return handle(request);
    });

    await expect(createFollowUp(input)).rejects.toThrow("response lost");
    expect(jobs).toHaveLength(1);
    expect(await createFollowUp(input)).toEqual(jobs[0]);
    expect(
      call.mock.calls.filter(([request]) => request.name === "herald_create_job"),
    ).toHaveLength(1);
  });

  it("does not reschedule a completed follow-up and does not duplicate it", async () => {
    await createFollowUp(input);
    jobs[0].status = "completed";
    await createFollowUp(input);
    expect(jobs).toHaveLength(1);
    await expect(
      createFollowUp({ ...input, runAt: "2026-12-13T10:00:00Z", sourceCursor: "turn-2" }),
    ).rejects.toThrow("already completed");
    expect(jobs[0].schedule.run_at).toBe(input.runAt);
  });

  it.each(["bad", "2026-02-30T10:00:00Z", "2026-12-10T10:00:00"])(
    "rejects invalid timestamps %s",
    async (runAt) => {
      await expect(createFollowUp({ ...input, runAt })).rejects.toThrow();
      expect(call).not.toHaveBeenCalled();
    },
  );

  it("reschedules and cancels only jobs carrying the Spark marker", async () => {
    const job = await createFollowUp(input);
    await rescheduleFollowUp(job.id, "2026-12-11T10:00:00Z");
    expect(jobs[0].schedule.run_at).toBe("2026-12-11T10:00:00Z");
    expect(jobs[0].params.created_by).toBe("spark");
    await cancelFollowUp(job.id);
    expect(jobs[0].status).toBe("cancelled");
    jobs.push(
      {
        id: "manual",
        name: "manual",
        target_role: "cos",
        drill_id: "timed-nudge",
        idempotency_key: "manual",
        status: "active",
        params: {},
        schedule: { run_at: input.runAt },
      },
      {
        id: "other",
        name: "other",
        target_role: "manager",
        drill_id: "timed-nudge",
        idempotency_key: "other",
        status: "active",
        params: {},
        schedule: { run_at: input.runAt },
      },
    );
    await expect(rescheduleFollowUp("manual", input.runAt)).rejects.toThrow();
    await expect(cancelFollowUp("other")).rejects.toThrow();
    expect(await listFollowUps()).toHaveLength(1);
  });

  it("does not treat a name-matching job without the marker as Spark's", async () => {
    await createFollowUp(input);
    jobs[0].params = { event: "project", message: "m", spark_source_cursor: "turn-1" };
    await expect(createFollowUp({ ...input, runAt: "2026-12-11T10:00:00Z" })).rejects.toThrow(
      "not owned by Spark",
    );
    expect(await listFollowUps()).toHaveLength(0);
  });

  it.each([
    ["high", 1],
    ["medium", 3],
    ["low", 7],
  ] as const)("infers %s urgency as %i calendar days in the chosen zone", async (urgency, days) => {
    const create = vi.fn<(input: unknown) => Promise<JobRef>>().mockResolvedValue({} as JobRef);
    const tool = toolNamed(
      tools(new Map([["c", "2026-03-07T12:00:00-05:00"]]), create),
      "create_follow_up",
    );
    await tool.execute("1", {
      topicKey: "p",
      message: "m",
      sourceCursor: "c",
      urgency,
      timezone: "New York",
    });
    const [sent] = create.mock.calls[0] as [{ runAt: string }];
    expect(Date.parse(sent.runAt)).toBe(
      Date.parse(`2026-03-${String(7 + days).padStart(2, "0")}T12:00:00-04:00`),
    );
  });

  it("defaults to the owner timezone, London, when none is configured", async () => {
    vi.stubEnv("HERALD_OWNER_TIMEZONE", "");
    const create = vi.fn<(input: unknown) => Promise<JobRef>>().mockResolvedValue({} as JobRef);
    const tool = toolNamed(
      tools(new Map([["c", "2026-03-07T12:00:00Z"]]), create),
      "create_follow_up",
    );
    await tool.execute("1", { topicKey: "p", message: "m", sourceCursor: "c", urgency: "high" });
    const [sent] = create.mock.calls[0] as [{ runAt: string }];
    expect(sent.runAt).toBe("2026-03-08T12:00:00.000Z");
    vi.unstubAllEnvs();
  });

  it("rejects an unknown timezone with suggestions and never calls Herald", async () => {
    const create = vi.fn<(input: unknown) => Promise<JobRef>>();
    const tool = toolNamed(
      tools(new Map([["c", "2026-03-07T12:00:00Z"]]), create),
      "create_follow_up",
    );
    await expect(
      tool.execute("1", {
        topicKey: "p",
        message: "m",
        sourceCursor: "c",
        urgency: "low",
        timezone: "Lodon",
      }),
    ).rejects.toThrow("Did you mean: Europe/London");
    expect(create).not.toHaveBeenCalled();
  });

  it("uses explicit owner time over urgency", async () => {
    const create = vi.fn<(input: unknown) => Promise<JobRef>>().mockResolvedValue({} as JobRef);
    const tool = toolNamed(
      tools(new Map([["c", "2026-03-07T12:00:00Z"]]), create),
      "create_follow_up",
    );
    await tool.execute("1", {
      topicKey: "p",
      message: "m",
      sourceCursor: "c",
      urgency: "high",
      runAt: input.runAt,
    });
    const [sent] = create.mock.calls[0] as [{ runAt: string }];
    expect(sent.runAt).toBe(input.runAt);
  });

  it("exposes reschedule, cancel and list tools that act only on Spark-owned jobs", async () => {
    const job = await createFollowUp(input);
    const exposed = tools(new Map());
    await toolNamed(exposed, "reschedule_follow_up").execute("1", {
      jobId: job.id,
      runAt: "2026-12-11T10:00:00Z",
    });
    expect(jobs[0].schedule.run_at).toBe("2026-12-11T10:00:00Z");
    const listed = await toolNamed(exposed, "list_follow_ups").execute("1", {});
    expect(JSON.stringify(listed)).toContain(job.id);
    await toolNamed(exposed, "cancel_follow_up").execute("1", { jobId: job.id });
    expect(jobs[0].status).toBe("cancelled");
  });

  it("dropping an already cancelled check-in sends nothing to Herald", async () => {
    const job = await createFollowUp(input);
    await cancelFollowUp(job.id);
    await cancelFollowUp(job.id);
    const cancels = call.mock.calls.filter(([request]) => request.name === "herald_cancel_job");
    expect(cancels).toHaveLength(1);
    expect(jobs[0].status).toBe("cancelled");
  });

  it("refuses a source cursor that is not a fresh owner turn", async () => {
    const create = vi.fn<(input: unknown) => Promise<JobRef>>();
    const tool = toolNamed(
      tools(new Map([["c", "2026-03-07T12:00:00Z"]]), create),
      "create_follow_up",
    );
    await expect(
      tool.execute("1", { topicKey: "p", message: "m", sourceCursor: "stale", urgency: "low" }),
    ).rejects.toThrow("Invalid follow-up input");
    expect(create).not.toHaveBeenCalled();
  });
});

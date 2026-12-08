import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { afterEach, expect, it, vi } from "vitest";
import type { TSchema } from "typebox";
import { Value } from "typebox/value";
import spark from "../index.ts";
import type { PassedResult, runSparkExploration } from "../explore.ts";
import type { startSparkLocalApi } from "../local-api.ts";
import type {
  clearPendingAnnealing,
  CuriositySeed,
  recordProbe,
  updateCuriositySeed,
} from "../seeds.ts";

type StartOptions = Parameters<typeof startSparkLocalApi>[0];
type Api = { close: () => Promise<void> };
type Entry = {
  id?: string;
  type: string;
  message?: { role: string; content?: string };
  customType?: string;
  data?: unknown;
};
interface Ctx {
  sessionManager: { getBranch: () => Entry[] };
}
type Handler = (event: unknown, ctx?: Ctx) => unknown;
interface FakeTool {
  name: string;
  parameters: TSchema;
  execute: (id: string, params: unknown) => Promise<unknown>;
}

const api = vi.hoisted(() => ({
  start: vi.fn<(options: StartOptions) => Promise<Api>>(),
  close: vi.fn(async (): Promise<void> => {}),
}));
const seeds = vi.hoisted(() => ({
  clear: vi.fn<typeof clearPendingAnnealing>(),
  record: vi.fn<typeof recordProbe>(),
  update: vi.fn<typeof updateCuriositySeed>(),
}));
const explore = vi.hoisted(() => ({ run: vi.fn<typeof runSparkExploration>() }));
vi.mock("../local-api.ts", () => ({ startSparkLocalApi: api.start }));
vi.mock("../seeds.ts", () => ({
  clearPendingAnnealing: seeds.clear,
  recordProbe: seeds.record,
  updateCuriositySeed: seeds.update,
}));
vi.mock("../explore.ts", () => ({ runSparkExploration: explore.run }));
const followUps = vi.hoisted(() => ({
  cancel: vi.fn((_jobId: string) => Promise.resolve()),
  list: vi.fn(() => Promise.resolve([])),
}));
vi.mock("../follow-ups.ts", () => ({
  cancelFollowUp: followUps.cancel,
  listFollowUps: followUps.list,
}));

afterEach(() => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
  seeds.clear.mockReset().mockResolvedValue(undefined);
  seeds.record.mockReset();
  explore.run.mockReset();
});

function fakePi(extra: Record<string, unknown> = {}) {
  const handlers: Record<string, Handler> = {};
  const tools: FakeTool[] = [];
  const pi = {
    registerTool: (tool: FakeTool) => tools.push(tool),
    on: (name: string, handler: Handler) => {
      handlers[name] = handler;
    },
    ...extra,
  };
  const emit = async (name: string, event: unknown = {}, ctx?: Ctx) => {
    await handlers[name]?.(event, ctx);
  };
  return { extension: pi as unknown as ExtensionAPI, emit, tools };
}

function startOptions(): StartOptions {
  const call = api.start.mock.calls.at(-1);
  if (!call) throw new Error("Spark API was not started");
  return call[0];
}

function branchCtx(entries: Entry[]): Ctx {
  return { sessionManager: { getBranch: () => entries } };
}

const passed: PassedResult = {
  kind: "passed",
  angle: "a",
  finding: "finding",
  whyOwnerCares: "reason",
  sourceUrl: "https://example.com",
};
const seedFixture: CuriositySeed = {
  id: "seed-1",
  topic: "DNA sequencing costs",
  notes: "Owner wonders why sequencing got cheaper",
  interest_level: 1,
  ignore_count: 0,
  probe_result_discarded_count: 0,
  explored_angles: [],
  pending_annealing: false,
  status: "active",
  first_mentioned_at: new Date(Date.now() - 5 * 3_600_000).toISOString(),
  last_mentioned_at: new Date(Date.now() - 5 * 3_600_000).toISOString(),
  last_probed_at: null,
  last_delivered_at: null,
  revision: 1,
};
const passedProbe: typeof runSparkExploration = async (
  _signal,
  _handoff,
  record = seeds.record,
) => {
  await record({ id: "seed", angle: "a", result: "passed", expectedRevision: 1 });
};

it("registers a drop tool for Spark check-ins that goes through Spark's ownership check", async () => {
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  vi.stubEnv("AGENT_ROLE", "cos");
  api.start.mockResolvedValue({ close: api.close });
  const cos = fakePi();
  spark(cos.extension);
  const tool = cos.tools.find((item) => item.name === "drop_spark_check_in");
  expect(tool).toBeDefined();
  await tool?.execute("1", { jobId: "job-7" });
  expect(followUps.cancel).toHaveBeenCalledWith("job-7");
});

it("registers the narrow seed feedback tool for CoS only", async () => {
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  vi.stubEnv("AGENT_ROLE", "manager");
  const manager = fakePi();
  spark(manager.extension);
  expect(manager.tools).toHaveLength(0);

  vi.stubEnv("AGENT_ROLE", "cos");
  const cos = fakePi();
  spark(cos.extension);
  const [tool] = cos.tools;
  expect(tool.name).toBe("update_curiosity_seed");
  await tool.execute("1", { seedId: "seed", feedback: "engaged" });
  expect(seeds.update).toHaveBeenCalledWith("seed", "engaged");
  expect(Value.Check(tool.parameters, { seedId: "seed", feedback: "maybe" })).toBe(false);
  expect(Value.Check(tool.parameters, { seedId: "seed", feedback: "retired" })).toBe(true);
});

it("retries a failed clear for the same owner input", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  seeds.clear.mockRejectedValueOnce(new Error("temporary failure"));
  const entries: Entry[] = [];
  const ctx = branchCtx(entries);
  const { extension, emit } = fakePi();
  spark(extension);
  await emit("session_start", {}, ctx);
  entries.push({ id: "new", type: "message", message: { role: "user" } });
  await emit("context", {}, ctx);
  await vi.waitFor(() => expect(seeds.clear).toHaveBeenCalledOnce());
  explore.run.mockImplementation(passedProbe);
  await expect(startOptions().trigger({ mode: "explore", observedCursor: null })).rejects.toThrow(
    "temporary failure",
  );
  expect(seeds.record).not.toHaveBeenCalled();
  await emit("context", {}, ctx);
  await vi.waitFor(() => expect(seeds.clear).toHaveBeenCalledTimes(2));
});

it.each(["same branch", "different branch"])(
  "retries a failed clear across a session transition to a %s",
  async (branch) => {
    vi.stubEnv("AGENT_ROLE", "cos");
    vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
    api.start.mockResolvedValue({ close: api.close });
    seeds.clear.mockRejectedValueOnce(new Error("temporary failure"));
    seeds.record.mockResolvedValue(true);
    explore.run.mockImplementation(passedProbe);
    const entries: Entry[] = [];
    const first = branchCtx(entries);
    const { extension, emit } = fakePi();
    spark(extension);
    await emit("session_start", {}, first);
    entries.push({ id: "new", type: "message", message: { role: "user" } });
    await emit("context", {}, first);
    await expect(startOptions().trigger({ mode: "explore", observedCursor: null })).rejects.toThrow(
      "temporary failure",
    );
    const second = branch === "same branch" ? first : branchCtx([]);
    await emit("session_start", {}, second);
    await emit("context", {}, second);
    await expect(
      startOptions().trigger({ mode: "explore", observedCursor: null }),
    ).resolves.toBeUndefined();
    expect(seeds.clear).toHaveBeenCalledTimes(2);
    expect(seeds.record).toHaveBeenCalledOnce();
  },
);

it("waits for an earlier probe record before clearing a later owner input", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  let finishRecord!: (value: boolean) => void;
  seeds.record.mockImplementationOnce(
    () =>
      new Promise<boolean>((resolve) => {
        finishRecord = resolve;
      }),
  );
  explore.run.mockImplementation(passedProbe);
  const entries: Entry[] = [];
  const ctx = branchCtx(entries);
  const { extension, emit } = fakePi({ sendMessage: vi.fn() });
  spark(extension);
  await emit("session_start", {}, ctx);
  const run = startOptions().trigger({ mode: "explore", observedCursor: null });
  await vi.waitFor(() => expect(seeds.record).toHaveBeenCalledOnce());
  entries.push({ id: "new", type: "message", message: { role: "user" } });
  await emit("context", {}, ctx);
  expect(seeds.clear).not.toHaveBeenCalled();
  finishRecord(true);
  await run;
  await vi.waitFor(() => expect(seeds.clear).toHaveBeenCalledOnce());
});

it("orders owner clears and probe records by arrival", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  let finishClear!: () => void;
  seeds.clear.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        finishClear = resolve;
      }),
  );
  let pending = false;
  seeds.record.mockImplementation(() => {
    pending = true;
    return Promise.resolve(true);
  });
  explore.run.mockImplementation(passedProbe);
  const entries: Entry[] = [];
  const ctx = branchCtx(entries);
  const { extension, emit } = fakePi({ sendMessage: vi.fn() });
  spark(extension);
  await emit("session_start", {}, ctx);
  const trigger = startOptions().trigger;
  entries.push({ id: "first", type: "message", message: { role: "user" } });
  await emit("context", {}, ctx);
  await emit("context", {}, ctx);
  const run = trigger({ mode: "explore", observedCursor: null });
  await Promise.resolve();
  expect(seeds.record).not.toHaveBeenCalled();
  finishClear();
  await run;
  expect(seeds.clear).toHaveBeenCalledOnce();
  expect(pending).toBe(true);
  seeds.clear.mockImplementationOnce(() => {
    pending = false;
    return Promise.resolve();
  });
  entries.push({ id: "second", type: "message", message: { role: "user" } });
  await emit("context", {}, ctx);
  await vi.waitFor(() => expect(pending).toBe(false));
});

it("hands a passed exploration to CoS as one private custom turn", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  explore.run.mockImplementation((_signal, handoff) => {
    handoff(passed, seedFixture);
    return Promise.resolve();
  });
  const sendMessage =
    vi.fn<
      (
        message: { display: boolean; content: string; details: unknown },
        options: { triggerTurn: boolean },
      ) => void
    >();
  const { extension, emit } = fakePi({ sendMessage });
  spark(extension);
  await emit("session_start", {}, branchCtx([]));
  await startOptions().trigger({ mode: "explore", observedCursor: null });
  expect(sendMessage).toHaveBeenCalledOnce();
  const [message, options] = sendMessage.mock.calls[0];
  expect(message.display).toBe(false);
  expect(message.content).toContain(passed.finding);
  expect(message.content).toContain(passed.sourceUrl);
  expect(message.content).toContain("DNA sequencing costs");
  expect(message.content).toContain("about 5 hours ago");
  expect(message.details).toMatchObject({ seedId: "seed-1", ...passed });
  expect(options.triggerTurn).toBe(true);
});

it("clears pending annealing for new persisted owner messages, not custom messages", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  const entries: Entry[] = [{ id: "old", type: "message", message: { role: "user" } }];
  const ctx = branchCtx(entries);
  const { extension, emit } = fakePi();
  spark(extension);
  await emit("session_start", {}, ctx);
  entries.push({ id: "custom", type: "custom_message", customType: "spark-finding" });
  await emit("context", {}, ctx);
  expect(seeds.clear).not.toHaveBeenCalled();
  entries.push({ id: "new", type: "message", message: { role: "user" } });
  await emit("context", {}, ctx);
  await vi.waitFor(() => expect(seeds.clear).toHaveBeenCalledOnce());
  await emit("context", {}, ctx);
  expect(seeds.clear).toHaveBeenCalledOnce();
});

it("restores the cursor, persists acknowledgements and closes on shutdown", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  const appendEntry = vi.fn();
  const entries: Entry[] = [
    { id: "a", type: "message", message: { role: "user", content: "hello" } },
    { type: "custom", customType: "spark-cursor", data: { cursor: "a" } },
  ];
  const { extension, emit } = fakePi({ appendEntry });
  spark(extension);
  await emit("session_start", {}, branchCtx(entries));
  const options = startOptions();
  expect(options.snapshot().hasUnprocessed).toBe(false);
  options.ack("a");
  expect(appendEntry).toHaveBeenCalledWith("spark-cursor", { cursor: "a" });
  await emit("session_shutdown");
  expect(api.close).toHaveBeenCalled();
});

it("does not regress or persist acknowledgements after session shutdown", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  const appendEntry = vi.fn();
  const entries: Entry[] = [
    { id: "a", type: "message", message: { role: "user", content: "first" } },
    { id: "b", type: "message", message: { role: "user", content: "second" } },
  ];
  const { extension, emit } = fakePi({ appendEntry });
  spark(extension);
  await emit("session_start", {}, branchCtx(entries));
  const options = startOptions();
  options.ack("b");
  options.ack("a");
  expect(appendEntry).toHaveBeenCalledTimes(1);
  expect(options.snapshot().hasUnprocessed).toBe(false);
  await emit("session_shutdown");
  options.ack("b");
  expect(appendEntry).toHaveBeenCalledTimes(1);
});

it("requires a token for CoS and does nothing for another role", async () => {
  vi.stubEnv("AGENT_ROLE", "other");
  const other = fakePi();
  spark(other.extension);
  expect(other.tools).toHaveLength(0);
  await other.emit("session_start", {}, branchCtx([]));
  expect(api.start).not.toHaveBeenCalled();

  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "");
  const cos = fakePi();
  spark(cos.extension);
  await expect(cos.emit("session_start", {}, branchCtx([]))).rejects.toThrow("SPARK_LOCAL_TOKEN");
  expect(api.start).not.toHaveBeenCalled();
});

it("closes and deactivates the old API before starting a new session", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  let finishClose!: () => void;
  const oldClose = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finishClose = resolve;
      }),
  );
  api.start.mockResolvedValueOnce({ close: oldClose }).mockResolvedValueOnce({ close: api.close });
  const appendEntry = vi.fn();
  const { extension, emit } = fakePi({ appendEntry });
  spark(extension);
  const first = branchCtx([
    { id: "a", type: "message", message: { role: "user", content: "first" } },
  ]);
  const second = branchCtx([
    { id: "b", type: "message", message: { role: "user", content: "second" } },
  ]);
  await emit("session_start", {}, first);
  const oldOptions = api.start.mock.calls[0][0];
  const switching = emit("session_start", {}, second);
  expect(oldClose).toHaveBeenCalledOnce();
  oldOptions.ack("a");
  expect(appendEntry).not.toHaveBeenCalled();
  expect(api.start).toHaveBeenCalledTimes(1);
  finishClose();
  await switching;
  expect(api.start).toHaveBeenCalledTimes(2);
  expect(api.start.mock.calls[1][0].snapshot().lastOwnerCursor).toBe("b");
  await emit("session_shutdown");
});

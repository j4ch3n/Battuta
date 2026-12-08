import { afterEach, expect, it, vi } from "vitest";
import spark from "../index.ts";

const api = vi.hoisted(() => ({ start: vi.fn(), close: vi.fn(async () => {}) }));
const seeds = vi.hoisted(() => ({ clear: vi.fn(async () => {}), record: vi.fn() }));
const explore = vi.hoisted(() => ({ run: vi.fn() }));
vi.mock("../local-api.ts", () => ({ startSparkLocalApi: api.start }));
vi.mock("../seeds.ts", () => ({ clearPendingAnnealing: seeds.clear, recordProbe: seeds.record }));
vi.mock("../explore.ts", () => ({ runSparkExploration: explore.run }));
afterEach(() => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
  seeds.clear.mockReset().mockResolvedValue(undefined);
  seeds.record.mockReset();
  explore.run.mockReset();
});

it("retries a failed clear for the same owner input", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  seeds.clear.mockRejectedValueOnce(new Error("temporary failure"));
  const handlers: Record<string, (...args: any[]) => any> = {};
  const entries: any[] = [];
  const ctx = { sessionManager: { getBranch: () => entries } };
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
  } as any);
  await handlers.session_start({}, ctx);
  entries.push({ id: "new", type: "message", message: { role: "user" } });
  await handlers.context({}, ctx);
  await vi.waitFor(() => expect(seeds.clear).toHaveBeenCalledOnce());
  explore.run.mockImplementation(async (_signal, _handoff, record) =>
    record({ id: "seed", angle: "a", result: "passed", expectedRevision: 1 }),
  );
  const trigger = api.start.mock.calls.at(-1)?.[0].trigger;
  await expect(trigger({ mode: "explore", observedCursor: null })).rejects.toThrow(
    "temporary failure",
  );
  expect(seeds.record).not.toHaveBeenCalled();
  await handlers.context({}, ctx);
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
    explore.run.mockImplementation(async (_signal, _handoff, record) =>
      record({ id: "seed", angle: "a", result: "passed", expectedRevision: 1 }),
    );
    const handlers: Record<string, (...args: any[]) => any> = {};
    const entries: any[] = [];
    const first = { sessionManager: { getBranch: () => entries } };
    spark({
      on: (name: string, handler: (...args: any[]) => any) => {
        handlers[name] = handler;
      },
    } as any);
    await handlers.session_start({}, first);
    entries.push({ id: "new", type: "message", message: { role: "user" } });
    await handlers.context({}, first);
    const trigger = api.start.mock.calls.at(-1)?.[0].trigger;
    await expect(trigger({ mode: "explore", observedCursor: null })).rejects.toThrow(
      "temporary failure",
    );
    const second = branch === "same branch" ? first : { sessionManager: { getBranch: () => [] } };
    await handlers.session_start({}, second);
    await handlers.context({}, second);
    const nextTrigger = api.start.mock.calls.at(-1)?.[0].trigger;
    await expect(nextTrigger({ mode: "explore", observedCursor: null })).resolves.toBe(true);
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
  explore.run.mockImplementation(async (_signal, _handoff, record) =>
    record({ id: "seed", angle: "a", result: "passed", expectedRevision: 1 }),
  );
  const handlers: Record<string, (...args: any[]) => any> = {};
  const entries: any[] = [];
  const ctx = { sessionManager: { getBranch: () => entries } };
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
    sendMessage: vi.fn(),
  } as any);
  await handlers.session_start({}, ctx);
  const run = api.start.mock.calls.at(-1)?.[0].trigger({ mode: "explore", observedCursor: null });
  await vi.waitFor(() => expect(seeds.record).toHaveBeenCalledOnce());
  entries.push({ id: "new", type: "message", message: { role: "user" } });
  await handlers.context({}, ctx);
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
  seeds.record.mockImplementation(async () => {
    pending = true;
    return true;
  });
  explore.run.mockImplementation(async (_signal, _handoff, record) =>
    record({ id: "seed", angle: "a", result: "passed", expectedRevision: 1 }),
  );
  const handlers: Record<string, (...args: any[]) => any> = {};
  const entries: any[] = [];
  const ctx = { sessionManager: { getBranch: () => entries } };
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
    sendMessage: vi.fn(),
  } as any);
  await handlers.session_start({}, ctx);
  const trigger = api.start.mock.calls.at(-1)?.[0].trigger;
  entries.push({ id: "first", type: "message", message: { role: "user" } });
  await handlers.context({}, ctx);
  await handlers.context({}, ctx);
  const run = trigger({ mode: "explore", observedCursor: null });
  await Promise.resolve();
  expect(seeds.record).not.toHaveBeenCalled();
  finishClear();
  await run;
  expect(seeds.clear).toHaveBeenCalledOnce();
  expect(pending).toBe(true);
  seeds.clear.mockImplementationOnce(async () => {
    pending = false;
  });
  entries.push({ id: "second", type: "message", message: { role: "user" } });
  await handlers.context({}, ctx);
  await vi.waitFor(() => expect(pending).toBe(false));
});

it("hands a passed exploration to CoS as one private custom turn", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  const result = {
    kind: "passed",
    angle: "angle",
    finding: "finding",
    whyOwnerCares: "reason",
    sourceUrl: "https://example.com",
  };
  explore.run.mockImplementation(async (_signal, handoff) => handoff(result, "seed-1"));
  const handlers: Record<string, (...args: any[]) => any> = {};
  const sendMessage = vi.fn();
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
    sendMessage,
  } as any);
  await handlers.session_start({}, { sessionManager: { getBranch: () => [] } });
  await api.start.mock.calls.at(-1)?.[0].trigger({ mode: "explore", observedCursor: null });
  expect(sendMessage).toHaveBeenCalledOnce();
  const [message, options] = sendMessage.mock.calls[0];
  expect(message.display).toBe(false);
  expect(message.content).toContain(result.finding);
  expect(message.content).toContain(result.sourceUrl);
  expect(message.content).toContain("seed-1");
  expect(message.details).toMatchObject({ seedId: "seed-1", ...result });
  expect(options.triggerTurn).toBe(true);
});

it("clears pending annealing for new persisted owner messages, not custom messages", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  const handlers: Record<string, (...args: any[]) => any> = {};
  const entries: any[] = [{ id: "old", type: "message", message: { role: "user" } }];
  const ctx = { sessionManager: { getBranch: () => entries } };
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
  } as any);
  await handlers.session_start({}, ctx);
  entries.push({ id: "custom", type: "custom_message", customType: "spark-finding" });
  await handlers.context({}, ctx);
  expect(seeds.clear).not.toHaveBeenCalled();
  entries.push({ id: "new", type: "message", message: { role: "user" } });
  await handlers.context({}, ctx);
  await vi.waitFor(() => expect(seeds.clear).toHaveBeenCalledOnce());
  await handlers.context({}, ctx);
  expect(seeds.clear).toHaveBeenCalledOnce();
});

it("restores the cursor, persists acknowledgements and closes on shutdown", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  const handlers: Record<string, (...args: any[]) => any> = {};
  const appendEntry = vi.fn();
  const entries = [
    { id: "a", type: "message", message: { role: "user", content: "hello" } },
    { type: "custom", customType: "spark-cursor", data: { cursor: "a" } },
  ];
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
    appendEntry,
  } as any);
  await handlers.session_start({}, { sessionManager: { getBranch: () => entries } });
  const options = api.start.mock.calls.at(-1)?.[0];
  expect(options.snapshot().hasUnprocessed).toBe(false);
  options.ack("a");
  expect(appendEntry).toHaveBeenCalledWith("spark-cursor", { cursor: "a" });
  await handlers.session_shutdown();
  expect(api.close).toHaveBeenCalled();
});

it("does not regress or persist acknowledgements after session shutdown", async () => {
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "test-token");
  api.start.mockResolvedValue({ close: api.close });
  const handlers: Record<string, (...args: any[]) => any> = {};
  const appendEntry = vi.fn();
  const entries = [
    { id: "a", type: "message", message: { role: "user", content: "first" } },
    { id: "b", type: "message", message: { role: "user", content: "second" } },
  ];
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
    appendEntry,
  } as any);
  await handlers.session_start({}, { sessionManager: { getBranch: () => entries } });
  const options = api.start.mock.calls.at(-1)?.[0];
  options.ack("b");
  options.ack("a");
  expect(appendEntry).toHaveBeenCalledTimes(1);
  expect(options.snapshot().hasUnprocessed).toBe(false);
  await handlers.session_shutdown();
  options.ack("b");
  expect(appendEntry).toHaveBeenCalledTimes(1);
});

it("requires a token for CoS and does nothing for another role", async () => {
  const handlers: Record<string, (...args: any[]) => any> = {};
  const pi = {
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
  } as any;
  vi.stubEnv("AGENT_ROLE", "other");
  spark(pi);
  expect(Object.keys(handlers)).toEqual([]);
  vi.stubEnv("AGENT_ROLE", "cos");
  vi.stubEnv("SPARK_LOCAL_TOKEN", "");
  spark(pi);
  await expect(handlers.session_start({}, {})).rejects.toThrow("SPARK_LOCAL_TOKEN");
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
  const handlers: Record<string, (...args: any[]) => any> = {};
  const appendEntry = vi.fn();
  spark({
    on: (name: string, handler: (...args: any[]) => any) => {
      handlers[name] = handler;
    },
    appendEntry,
  } as any);
  const first = {
    sessionManager: {
      getBranch: () => [{ id: "a", type: "message", message: { role: "user", content: "first" } }],
    },
  };
  const second = {
    sessionManager: {
      getBranch: () => [{ id: "b", type: "message", message: { role: "user", content: "second" } }],
    },
  };
  await handlers.session_start({}, first);
  const oldOptions = api.start.mock.calls[0][0];
  const switching = handlers.session_start({}, second);
  expect(oldClose).toHaveBeenCalledOnce();
  oldOptions.ack("a");
  expect(appendEntry).not.toHaveBeenCalled();
  expect(api.start).toHaveBeenCalledTimes(1);
  finishClose();
  await switching;
  expect(api.start).toHaveBeenCalledTimes(2);
  expect(api.start.mock.calls[1][0].snapshot().lastOwnerCursor).toBe("b");
  await handlers.session_shutdown();
});

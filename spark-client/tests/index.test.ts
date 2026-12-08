import { afterEach, expect, it, vi } from "vitest";
import spark from "../index.ts";

const api = vi.hoisted(() => ({ start: vi.fn(), close: vi.fn(async () => {}) }));
vi.mock("../local-api.ts", () => ({ startSparkLocalApi: api.start }));
afterEach(() => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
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

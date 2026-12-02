import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { afterEach, expect, test, vi } from "vitest";
import dreamExtension, { runDream } from "../dream-extension.ts";
import { fakeMemory, parseArchive } from "./fake-memory.ts";

const directories: string[] = [];
afterEach(async () => {
  vi.unstubAllEnvs();
  await Promise.all(directories.splice(0).map((d) => rm(d, { recursive: true, force: true })));
});
const noSleep = async () => {};

async function sessionDir(withMessage: boolean) {
  const dir = await mkdtemp(join(tmpdir(), "dream-test-"));
  directories.push(dir);
  if (withMessage)
    await writeFile(
      join(dir, "a.jsonl"),
      [
        { type: "session", id: "conv", timestamp: new Date().toISOString(), cwd: dir },
        {
          type: "message",
          id: "u1",
          timestamp: new Date().toISOString(),
          message: { role: "user", content: "MockTest's client is Acme" },
        },
      ]
        .map((e) => JSON.stringify(e))
        .join("\n"),
    );
  return dir;
}

function statuses(...states: object[]) {
  return () => (states.length > 1 ? states.shift() : states[0]);
}

test("uploads, starts and reports the finished dream", async () => {
  const { client, calls, uploads } = fakeMemory({
    memory_dream_status: statuses(
      { status: "idle" },
      { status: "running", step: "distill" },
      {
        status: "succeeded",
        report: {
          distill: { "cos-2026-11-26": { batches: [{ written: ["a", "b"] }] } },
          overviews: ["mocktest"],
        },
      },
    ),
    memory_dream_start: { status: "started" },
  });
  const result = await runDream(client, {
    sessionDir: await sessionDir(true),
    signal: new AbortController().signal,
    sleep: noSleep,
  });
  expect(calls.map(([name]) => name)).toEqual([
    "memory_dream_status",
    "memory_dream_start",
    "memory_dream_status",
    "memory_dream_status",
  ]);
  expect(parseArchive(uploads[0]).map((line) => line.entry_id)).toEqual(["u1"]);
  expect(result).toMatchObject({
    status: "succeeded",
    memories_written: 2,
    overviews_refreshed: ["mocktest"],
  });
});

test("skips the upload when there is nothing new but still dreams", async () => {
  const { client, uploads } = fakeMemory({
    memory_dream_status: statuses(
      { status: "idle", last_success_at: new Date().toISOString() },
      { status: "succeeded", report: {} },
    ),
    memory_dream_start: { status: "started" },
  });
  const result = await runDream(client, {
    sessionDir: await sessionDir(false),
    signal: new AbortController().signal,
    sleep: noSleep,
  });
  expect(uploads).toEqual([]);
  expect(result.status).toBe("succeeded");
});

test("reports a dream that is already running without uploading", async () => {
  const { client, uploads, calls } = fakeMemory({
    memory_dream_status: { status: "running", step: "consolidate" },
  });
  expect(
    await runDream(client, {
      sessionDir: await sessionDir(true),
      signal: new AbortController().signal,
      sleep: noSleep,
    }),
  ).toEqual({
    status: "already_running",
    step: "consolidate",
  });
  expect(uploads).toEqual([]);
  expect(calls.map(([name]) => name)).toEqual(["memory_dream_status"]);
});

test("reports a failed dream with its step", async () => {
  const { client } = fakeMemory({
    memory_dream_status: statuses(
      { status: "idle" },
      { status: "failed", step: "distill", error: "ReasonerUnavailableError: claude" },
    ),
    memory_dream_start: { status: "started" },
  });
  const result = await runDream(client, {
    sessionDir: await sessionDir(false),
    signal: new AbortController().signal,
    sleep: noSleep,
  });
  expect(result).toMatchObject({
    status: "failed",
    step: "distill",
    error: "ReasonerUnavailableError: claude",
  });
});

test("a finished dream reports success with its counts and no in-progress step", async () => {
  const uploaded = { days: { "2026-11-26": { entries: 1 } } };
  const { client } = fakeMemory({
    memory_dream_status: statuses(
      { status: "idle" },
      { status: "running", step: "consolidate" },
      {
        status: "succeeded",
        step: "overviews",
        started_at: "2026-11-27T05:30:00Z",
        finished_at: "2026-11-27T06:40:00Z",
        report: {
          distill: {
            "cos-2026-11-26": { batches: [{ written: ["a", "b"] }, { written: ["c"] }] },
            "cos-2026-11-27": { batches: [{ written: ["d"] }, {}] },
          },
          consolidate: {
            actions: 3,
            decisions: [{ kind: "merge" }],
            open_proposals: 1,
            report: "r",
          },
          overviews: ["mocktest"],
        },
      },
    ),
    memory_dream_start: { status: "started" },
  });
  client.uploadArchive = () => Promise.resolve(uploaded);
  const result = await runDream(client, {
    sessionDir: await sessionDir(true),
    signal: new AbortController().signal,
    sleep: noSleep,
  });
  expect(result).toMatchObject({
    status: "succeeded",
    started_at: "2026-11-27T05:30:00Z",
    finished_at: "2026-11-27T06:40:00Z",
    memories_written: 4,
    consolidation: { actions: 3, decisions: [{ kind: "merge" }], open_proposals: 1, report: "r" },
    overviews_refreshed: ["mocktest"],
  });
  expect(result).not.toHaveProperty("step");
  expect((result as { uploaded: unknown }).uploaded).toBe(uploaded);
});

test("a failed dream reports its failed step and no success counts", async () => {
  const { client } = fakeMemory({
    memory_dream_status: statuses(
      { status: "idle" },
      {
        status: "failed",
        step: "distill",
        error: "ReasonerUnavailableError: claude",
        report: {
          failed_step: "consolidate",
          distill: { "cos-2026-11-26": { batches: [{ written: ["a"] }] } },
          consolidate: { actions: 2 },
        },
      },
    ),
    memory_dream_start: { status: "started" },
  });
  const result = await runDream(client, {
    sessionDir: await sessionDir(false),
    signal: new AbortController().signal,
    sleep: noSleep,
  });
  expect(result).toMatchObject({
    status: "failed",
    step: "consolidate",
    error: "ReasonerUnavailableError: claude",
  });
  expect(result).not.toHaveProperty("memories_written");
  expect(result).not.toHaveProperty("consolidation");
  expect(result).not.toHaveProperty("overviews_refreshed");
});

test("talk during a running dream is uploaded by the next dream", async () => {
  // The previous run started 15 minutes ago; the service records its start as last_success_at.
  const { client, uploads } = fakeMemory({
    memory_dream_status: statuses(
      { status: "succeeded", last_success_at: new Date(Date.now() - 15 * 60_000).toISOString() },
      { status: "succeeded", report: {} },
    ),
    memory_dream_start: { status: "started" },
  });
  await runDream(client, {
    sessionDir: await sessionDir(true),
    signal: new AbortController().signal,
    sleep: noSleep,
  });
  expect(parseArchive(uploads[0]).map((line) => line.entry_id)).toEqual(["u1"]);
});

type Sent = { details: Record<string, unknown> };

async function cos(replies: Parameters<typeof fakeMemory>[0]) {
  vi.stubEnv("AGENT_ROLE", "cos");
  const dir = await sessionDir(false);
  const lockPath = join(dir, "dream.lock");
  const memory = fakeMemory(replies);
  let tool: { execute: (...args: unknown[]) => Promise<{ details: Record<string, unknown> }> };
  const sendMessage = vi.fn<(message: Sent, options: unknown) => void>();
  const pi = {
    registerTool: (registered: typeof tool) => (tool = registered),
    sendMessage,
  } as unknown as ExtensionAPI;
  dreamExtension(pi, memory.client, lockPath, 0);
  const ctx = { ui: { setStatus: vi.fn() }, sessionManager: { getSessionDir: () => dir } };
  const call = async (params: object = {}) =>
    (await tool.execute("id", params, undefined, undefined, ctx)).details;
  return { ...memory, lockPath, sendMessage, call };
}

test("fires the dream, returns at once, then clears the lock and injects the result", async () => {
  let finish = () => {};
  const finished = new Promise<void>((resolve) => (finish = resolve));
  const done = {
    status: "succeeded",
    report: { distill: { d: { batches: [{ written: ["a"] }] } } },
  };
  let poll = 0;
  const dream = await cos({
    memory_dream_status: () => (poll++ === 0 ? { status: "idle" } : finished.then(() => done)),
    memory_dream_start: { status: "started" },
  });
  expect(await dream.call()).toMatchObject({ status: "started" });
  expect(JSON.parse(await readFile(dream.lockPath, "utf8"))).toMatchObject({ pid: process.pid });
  expect(dream.sendMessage).not.toHaveBeenCalled();
  finish();
  await vi.waitFor(() => expect(dream.sendMessage).toHaveBeenCalledTimes(1));
  const [message, options] = dream.sendMessage.mock.calls[0];
  expect(message.details).toMatchObject({ status: "succeeded", memories_written: 1 });
  expect(options).toEqual({ triggerTurn: true, deliverAs: "followUp" });
  expect(existsSync(dream.lockPath)).toBe(false);
});

test("a leftover lock is reported and nothing starts", async () => {
  const dream = await cos({});
  const lock = { pid: 1, started_at: "2026-12-01T05:30:00.000Z" };
  await writeFile(dream.lockPath, JSON.stringify(lock));
  expect(await dream.call()).toMatchObject({ status: "lock_found", lock });
  expect(dream.calls).toEqual([]);
  expect(JSON.parse(await readFile(dream.lockPath, "utf8"))).toEqual(lock);
});

test("force_clear_lock replaces a leftover lock and starts", async () => {
  const dream = await cos({
    memory_dream_status: statuses({ status: "idle" }, { status: "succeeded", report: {} }),
    memory_dream_start: { status: "started" },
  });
  await writeFile(dream.lockPath, JSON.stringify({ pid: 1 }));
  expect(await dream.call({ force_clear_lock: true })).toMatchObject({ status: "started" });
  await vi.waitFor(() => expect(dream.sendMessage).toHaveBeenCalledTimes(1));
  expect(existsSync(dream.lockPath)).toBe(false);
});

test.each([{}, { force_clear_lock: true }])(
  "a second call %j while this CoS's dream runs reports already_running",
  async (params) => {
    const dream = await cos({
      memory_dream_status: statuses(
        { status: "idle" },
        { status: "running" },
        { status: "succeeded", report: {} },
      ),
      memory_dream_start: { status: "started" },
    });
    expect(await dream.call()).toMatchObject({ status: "started" });
    expect(await dream.call(params)).toMatchObject({ status: "already_running" });
    expect(existsSync(dream.lockPath)).toBe(true);
    await vi.waitFor(() => expect(dream.sendMessage).toHaveBeenCalledTimes(1));
    expect(dream.calls.filter(([name]) => name === "memory_dream_start")).toHaveLength(1);
  },
);

test.each([
  ["a failed run", { status: "failed", step: "distill", error: "boom" }],
  ["a service error", new Error("service down")],
])("%s clears the lock and injects a failed result", async (_name, outcome) => {
  let poll = 0;
  const dream = await cos({
    memory_dream_status: () => {
      if (poll++ === 0) return { status: "idle" };
      if (outcome instanceof Error) throw outcome;
      return outcome;
    },
    memory_dream_start: { status: "started" },
  });
  await dream.call();
  await vi.waitFor(() => expect(dream.sendMessage).toHaveBeenCalledTimes(1));
  expect(dream.sendMessage.mock.calls[0][0].details).toMatchObject({ status: "failed" });
  expect(existsSync(dream.lockPath)).toBe(false);
});

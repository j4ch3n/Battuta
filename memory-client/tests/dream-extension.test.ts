import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, expect, test, vi } from "vitest";
import { runDream } from "../dream-extension.ts";
import { fakeMemory, parseArchive } from "./fake-memory.ts";

const directories: string[] = [];
afterEach(async () => {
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

test("a dream still running after the wait reports it as running in the background", async () => {
  const { client } = fakeMemory({
    memory_dream_status: statuses(
      { status: "idle" },
      { status: "running", step: "consolidate", started_at: "2026-11-27T05:30:00Z" },
    ),
    memory_dream_start: { status: "started" },
  });
  const result = await runDream(client, {
    sessionDir: await sessionDir(false),
    signal: new AbortController().signal,
    sleep: () => new Promise((resolve) => setTimeout(resolve, 5)),
    maxWaitMs: 1,
  });
  expect(result).toMatchObject({
    status: "still_running",
    step: "consolidate",
    started_at: "2026-11-27T05:30:00Z",
    uploaded: { days: {} },
  });
  expect((result as { note?: string }).note).toMatch(/background/);
  expect(result.status).not.toBe("succeeded");
  expect(result.status).not.toBe("failed");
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

test("by default the dream waits at least 120 minutes before giving up", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    const { client } = fakeMemory({
      memory_dream_status: statuses({ status: "idle" }, { status: "running", step: "distill" }),
      memory_dream_start: { status: "started" },
    });
    const start = Date.now();
    const result = await runDream(client, {
      sessionDir: await sessionDir(false),
      signal: new AbortController().signal,
      pollMs: 60_000,
      sleep: (ms) => {
        vi.setSystemTime(Date.now() + ms);
        return Promise.resolve();
      },
    });
    expect(result.status).toBe("still_running");
    const waited = Date.now() - start;
    expect(waited).toBeGreaterThanOrEqual(120 * 60_000);
    expect(waited).toBeLessThanOrEqual(122 * 60_000);
  } finally {
    vi.useRealTimers();
  }
});

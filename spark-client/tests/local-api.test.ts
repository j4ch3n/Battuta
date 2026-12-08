import { createServer } from "node:net";
import { request } from "node:http";
import { afterEach, expect, it, vi } from "vitest";
import { startSparkLocalApi } from "../local-api.ts";
import { collectSparkSnapshot } from "../session.ts";

let close: (() => Promise<void>) | undefined;
let nextPort = 9000;
afterEach(async () => {
  await close?.();
  close = undefined;
});

async function port() {
  for (let n = nextPort; n < 10000; n++) {
    const server = createServer();
    const ok = await new Promise<boolean>((resolve) => {
      server.once("error", () => resolve(false));
      server.listen(n, "127.0.0.1", () => server.close(() => resolve(true)));
    });
    if (ok) {
      nextPort = n + 1;
      return n;
    }
  }
  throw new Error("No test port");
}

it("validates requests and acknowledges only the observed successful triage", async () => {
  const p = await port();
  const entries = [
    {
      id: "a",
      type: "message",
      timestamp: "2026-12-08T10:00:00Z",
      message: { role: "user", content: "hello" },
    },
  ];
  let cursor: string | null = null;
  let finish!: () => void;
  const trigger = vi.fn(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const api = await startSparkLocalApi({
    port: p,
    token: "secret",
    snapshot: () => collectSparkSnapshot(entries, cursor, Date.now()),
    ack: (value) => {
      cursor = value;
    },
    trigger,
  });
  close = api.close;
  const url = `http://127.0.0.1:${p}`;
  const headers = { authorization: "Bearer secret", "content-type": "application/json" };
  expect((await fetch(`${url}/state`)).status).toBe(401);
  expect((await fetch(`${url}/state`, { headers: { authorization: "Bearer wrong" } })).status).toBe(
    401,
  );
  const badHost = await new Promise<number | undefined>((resolve, reject) => {
    const req = request(`${url}/state`, { headers: { ...headers, host: "evil.test" } }, (res) => {
      res.resume();
      resolve(res.statusCode);
    });
    req.on("error", reject);
    req.end();
  });
  expect(badHost).toBe(403);
  const post = (path: string, body: string) => fetch(url + path, { method: "POST", headers, body });
  expect((await post("/trigger", "{")).status).toBe(400);
  expect((await post("/trigger", JSON.stringify({ data: "x".repeat(100_000) }))).status).toBe(413);
  const body = JSON.stringify({ mode: "triage", observedCursor: "a", categories: ["follow_up"] });
  expect((await post("/trigger", body)).status).toBe(400);
  expect((await fetch(`${url}/state`, { headers })).status).toBe(200);
  expect(
    (
      await post(
        "/trigger",
        JSON.stringify({ mode: "triage", observedCursor: "a", categories: ["other"] }),
      )
    ).status,
  ).toBe(400);
  expect((await post("/trigger", body)).status).toBe(202);
  const readState = async () =>
    (await (await fetch(`${url}/state`, { headers })).json()) as {
      workerRunning: boolean;
      hasUnprocessed: boolean;
    };
  expect((await readState()).workerRunning).toBe(true);
  expect((await post("/trigger", body)).status).toBe(409);
  entries.push({
    id: "b",
    type: "message",
    timestamp: "2026-12-08T10:00:00Z",
    message: { role: "user", content: "new" },
  });
  finish();
  await vi.waitFor(() => expect(cursor).toBe("a"));
  expect((await readState()).hasUnprocessed).toBe(true);
  expect((await post("/state/ack", JSON.stringify({ cursor: "invalid" }))).status).toBe(400);
  expect((await post("/state/ack", JSON.stringify({ cursor: "b" }))).status).toBe(200);
  expect(cursor).toBe("b");
});

it("releases admission on failed worker without acknowledging", async () => {
  const p = await port();
  const ack = vi.fn();
  const snapshot = () =>
    collectSparkSnapshot(
      [{ id: "a", type: "message", message: { role: "user", content: "hi" } }],
      null,
      0,
    );
  const api = await startSparkLocalApi({
    port: p,
    token: "secret",
    snapshot,
    ack,
    trigger: () => Promise.reject(new Error("failure")),
  });
  close = api.close;
  await fetch(`http://127.0.0.1:${p}/state`, { headers: { authorization: "Bearer secret" } });
  const post = () =>
    fetch(`http://127.0.0.1:${p}/trigger`, {
      method: "POST",
      headers: { authorization: "Bearer secret", "content-type": "application/json" },
      body: JSON.stringify({ mode: "triage", observedCursor: "a", categories: ["curiosity_seed"] }),
    });
  expect((await post()).status).toBe(202);
  expect((await post()).status).toBe(202);
  expect(ack).not.toHaveBeenCalled();
});

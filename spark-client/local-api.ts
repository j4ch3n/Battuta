import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";
import type { SparkSnapshot } from "./session.ts";

export type TriggerRequest =
  | { mode: "triage"; observedCursor: string; categories: ("follow_up" | "curiosity_seed")[] }
  | { mode: "explore"; observedCursor: string | null };

export async function startSparkLocalApi(options: {
  port: number;
  token: string;
  snapshot: () => SparkSnapshot;
  ack: (cursor: string) => void;
  trigger: (request: TriggerRequest) => Promise<void>;
}): Promise<{ close(): Promise<void> }> {
  if (!options.token) throw new Error("Spark token required");
  let busy = false;
  const observed = new Set<string>();
  const server = createServer(async (req, res) => {
    const send = (status: number, body: unknown = {}) => {
      res.writeHead(status, { "content-type": "application/json" });
      res.end(JSON.stringify(body));
    };
    if (
      req.socket.remoteAddress !== "127.0.0.1" ||
      req.headers.host !== `127.0.0.1:${options.port}`
    )
      return send(403);
    const actual = Buffer.from(req.headers.authorization ?? "");
    const expected = Buffer.from(`Bearer ${options.token}`);
    if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) return send(401);
    if (req.method === "GET" && req.url === "/state") {
      const snapshot = options.snapshot();
      if (snapshot.lastOwnerCursor) observed.add(snapshot.lastOwnerCursor);
      return send(200, { ...snapshot, workerRunning: busy });
    }
    if (req.method !== "POST" || !["/state/ack", "/trigger"].includes(req.url ?? ""))
      return send(404);
    let size = 0;
    const chunks: Buffer[] = [];
    for await (const chunk of req) {
      size += chunk.length;
      if (size > 16_384) return send(413);
      chunks.push(chunk);
    }
    let data: Record<string, unknown>;
    try {
      const parsed: unknown = JSON.parse(Buffer.concat(chunks).toString());
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return send(400);
      data = parsed as Record<string, unknown>;
    } catch {
      return send(400);
    }
    if (req.url === "/state/ack") {
      if (typeof data.cursor !== "string" || !observed.has(data.cursor)) return send(400);
      options.ack(data.cursor);
      return send(200);
    }
    if (data.mode !== "triage" && data.mode !== "explore") return send(400);
    if (
      data.mode === "triage" &&
      (typeof data.observedCursor !== "string" ||
        !observed.has(data.observedCursor) ||
        !Array.isArray(data.categories) ||
        !data.categories.length ||
        data.categories.some(
          (category) => category !== "follow_up" && category !== "curiosity_seed",
        ))
    )
      return send(400);
    if (
      data.mode === "explore" &&
      data.observedCursor !== null &&
      (typeof data.observedCursor !== "string" || !observed.has(data.observedCursor))
    )
      return send(400);
    if (busy) return send(409);
    busy = true;
    const request = data as TriggerRequest;
    void Promise.resolve()
      .then(() => options.trigger(request))
      .then(() => {
        if (request.mode === "triage") options.ack(request.observedCursor);
      })
      .catch(() => {})
      .finally(() => {
        busy = false;
      });
    return send(202);
  });
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(options.port, "127.0.0.1", resolve);
  });
  return {
    close: () =>
      new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      ),
  };
}

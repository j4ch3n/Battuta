import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { createClient, type RealtimeChannel } from "@supabase/supabase-js";
import { localEnv, rpc, withDatabaseTest } from "./helpers.ts";

async function subscribed(channel: RealtimeChannel) {
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Realtime subscription timed out")), 5000);
    channel.subscribe((state) => {
      if (state === "SUBSCRIBED") {
        clearTimeout(timer);
        resolve();
      }
      if (state === "CHANNEL_ERROR" || state === "TIMED_OUT") {
        clearTimeout(timer);
        reject(new Error(`Realtime ${state}`));
      }
    });
  });
}
async function observed(check: () => boolean) {
  const end = Date.now() + 5000;
  while (!check()) {
    if (Date.now() > end) throw new Error("Committed assignment change not received");
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}
function authenticatedToken() {
  const encode = (value: unknown) => Buffer.from(JSON.stringify(value)).toString("base64url");
  const input =
    encode({ alg: "HS256", typ: "JWT" }) +
    "." +
    encode({
      role: "authenticated",
      sub: crypto.randomUUID(),
      exp: Math.floor(Date.now() / 1000) + 300,
    });
  return (
    input +
    "." +
    createHmac("sha256", localEnv("SUPABASE_TEST_JWT_SECRET")).update(input).digest("base64url")
  );
}

interface Change {
  eventType: string;
  new: Record<string, unknown>;
  old: Record<string, unknown>;
}

Deno.test(
  "backend secret receives committed assignment changes with the old row; anonymous/users receive no rows",
  () =>
    withDatabaseTest(async (sql, project) => {
      const url = localEnv("SUPABASE_URL"),
        anonKey = localEnv("SUPABASE_ANON_KEY");
      const config = { auth: { persistSession: false, autoRefreshToken: false } };
      const admin = createClient(url, localEnv("SUPABASE_SECRET_KEY"), config);
      const anon = createClient(url, anonKey, config);
      const token = authenticatedToken();
      const user = createClient(url, anonKey, {
        ...config,
        global: { headers: { Authorization: `Bearer ${token}` } },
      });
      await user.realtime.setAuth(token);
      const received: Change[][] = [[], [], []];
      const clients = [admin, anon, user];
      try {
        for (let i = 0; i < clients.length; i++) {
          const channel = clients[i]
            .channel(`assignment-changes-test-${crypto.randomUUID()}`)
            .on(
              "postgres_changes",
              { event: "*", schema: "public", table: "assignments" },
              (event) => received[i].push(event as unknown as Change),
            );
          await subscribed(channel);
        }
        assert.equal((await admin.from("assignments").select("id").limit(1)).error, null);
        for (const client of [anon, user])
          assert.notEqual((await client.from("assignments").select("id").limit(1)).error, null);
        const seen = (check: (change: Change) => boolean) =>
          observed(() => received[0].some(check));
        const first = await rpc(sql, "assignment_create", [project, "Warm up", ["Step"], "", []]);
        // Channel acknowledgement can precede the initial WAL reader; establish the stream first.
        const deadline = Date.now() + 5000;
        while (!received[0].some((change) => change.new.id === first.assignment.id)) {
          if (Date.now() > deadline)
            throw new Error("Authorized Realtime stream never became ready");
          await sql`update public.assignments set updated_at=updated_at+interval '1 microsecond' where id=${first.assignment.id}`;
          await new Promise((resolve) => setTimeout(resolve, 50));
        }
        const rollback = new Error("rollback");
        await assert.rejects(
          sql.begin(async (tx) => {
            await rpc(tx, "assignment_create", [
              project,
              "Rolled back",
              ["No publication"],
              "",
              [],
            ]);
            throw rollback;
          }),
          (error) => error === rollback,
        );
        const created = await rpc(sql, "assignment_create", [project, "Signal", ["Step"], "", []]);
        const id = created.assignment.id;
        await seen((change) => change.eventType === "INSERT" && change.new.id === id);
        received[0].length = 0;
        await rpc(sql, "assignment_append_todos", [project, id, ["Another step"]]);
        await seen((change) => change.eventType === "UPDATE" && change.new.id === id);
        await rpc(sql, "assignment_close", [project, id, "cancelled"]);
        await seen(
          (change) =>
            change.new.id === id &&
            change.new.status === "cancelled" &&
            change.old.status === "active",
        );
        assert.equal(
          received[0].some((change) => change.new.goal === "Rolled back"),
          false,
        );
        // Unauthorized subscribers may see an event, but never its row.
        for (const change of [...received[1], ...received[2]]) {
          assert.deepEqual(change.new ?? {}, {});
          assert.deepEqual(change.old ?? {}, {});
        }
      } finally {
        await Promise.all(clients.map((client) => client.removeAllChannels()));
      }
    }),
);

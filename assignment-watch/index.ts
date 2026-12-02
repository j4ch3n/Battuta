import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { claimNotice, NOTICE, orderClaimNotices, type Row } from "./claims.ts";

/** Tells the agent when a worker claims an assignment, without starting a turn. */
export default function (pi: ExtensionAPI) {
  let db: SupabaseClient | undefined;
  let channel: ReturnType<SupabaseClient["channel"]> | undefined;
  const stop = async () => {
    if (db && channel) await db.removeChannel(channel);
    db = undefined;
    channel = undefined;
  };

  pi.on("context", (event) => ({ messages: orderClaimNotices(event.messages) }));

  pi.on("session_start", async () => {
    await stop();
    const url = process.env.SUPABASE_URL,
      key = process.env.SUPABASE_SECRET_KEY;
    if (!url || !key) {
      console.error(
        "[assignment-watch] SUPABASE_URL and SUPABASE_SECRET_KEY are required; claim notices are off",
      );
      return;
    }
    db = createClient(url, key, { auth: { persistSession: false, autoRefreshToken: false } });
    channel = db
      .channel(`assignment-claims-${crypto.randomUUID()}`)
      .on(
        "postgres_changes",
        { event: "UPDATE", schema: "public", table: "assignments" },
        (change: { old?: Row; new?: Row }) => {
          const text = claimNotice(change);
          if (text)
            pi.sendMessage(
              { customType: NOTICE, content: text, display: true },
              { deliverAs: "nextTurn" },
            );
        },
      )
      .subscribe();
  });

  pi.on("session_shutdown", stop);
}

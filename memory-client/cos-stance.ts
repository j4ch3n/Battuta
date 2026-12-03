import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { renderStance } from "./cos-stance-schema.ts";
import { loadStance, stanceDir } from "./cos-stance-store.ts";

const SECTION = "cos-stance";

/**
 * CoS working stance: a separate, read-only layer next to the owner card. It never writes the
 * stance file and never throws; a missing file injects nothing.
 */
export default function cosStance(
  pi: ExtensionAPI,
  directory: () => string | undefined = stanceDir,
  now: () => Date = () => new Date(),
) {
  if (process.env.AGENT_ROLE !== "cos") return;
  let block = "";

  async function refresh(ctx: ExtensionContext) {
    block = "";
    let failure: string | undefined;
    try {
      const dir = directory();
      const loaded = dir ? await loadStance(dir) : ({ status: "absent" } as const);
      if (loaded.status === "ok") block = renderStance(loaded.stance, now());
      if (loaded.status === "unavailable") failure = loaded.error;
    } catch (error) {
      failure = error instanceof Error ? error.message.slice(0, 200) : "unreadable";
    }
    if (failure) console.error(`cos stance: ${failure}`);
    ctx.ui.setStatus(SECTION, failure ? "CoS stance unavailable" : undefined);
  }

  pi.on("session_start", (_event, ctx) => refresh(ctx));
  pi.on("session_compact", (_event, ctx) => refresh(ctx));
  pi.on("before_agent_start", (event) => {
    if (block) event.systemPromptOptions.sections[SECTION] = block;
  });

  // After the owner card: this extension is registered after memory-client, so its system
  // message is already in the leading system run when this handler sees the messages.
  pi.on("context_with_system", (event) => {
    if (!block) return;
    const first = event.messages.findIndex((message) => message.role !== "system");
    const index = first === -1 ? event.messages.length : first;
    return {
      messages: [
        ...event.messages.slice(0, index),
        { role: "system" as const, content: block, timestamp: Date.now() },
        ...event.messages.slice(index),
      ],
    };
  });
}

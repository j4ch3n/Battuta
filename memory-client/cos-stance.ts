import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { extractArchiveLines, windowStart } from "./conversation-extract.ts";
import { runStanceUpdate, type InferStance } from "./cos-stance-infer.ts";
import { modelInfer } from "./cos-stance-model.ts";
import { renderStance } from "./cos-stance-schema.ts";
import { loadStance, stanceDir } from "./cos-stance-store.ts";

const SECTION = "cos-stance";
export const STANCE_TOOL = "cos_stance_update";

/** Boundaries the update tool depends on; tests replace them, production uses the defaults. */
export interface StanceUpdateDeps {
  lines: typeof extractArchiveLines;
  infer: (ctx: ExtensionContext, signal?: AbortSignal) => InferStance;
}

const reply = (result: Record<string, unknown>, isError = false) => ({
  isError,
  content: [{ type: "text" as const, text: JSON.stringify(result) }],
  details: result,
});

/**
 * CoS working stance: a separate layer next to the owner card. The prompt layer only reads the
 * stance file and never throws; a missing file injects nothing. The `cos_stance_update` tool is the
 * only writer, and runs only when the weekly stance prompt (or the owner) asks for it.
 */
export default function cosStance(
  pi: ExtensionAPI,
  directory: () => string | undefined = stanceDir,
  now: () => Date = () => new Date(),
  deps: Partial<StanceUpdateDeps> = {},
) {
  if (process.env.AGENT_ROLE !== "cos") return;
  const readLines = deps.lines ?? extractArchiveLines;
  const makeInfer = deps.infer ?? ((ctx, signal) => modelInfer(ctx, signal));
  let block = "";
  let updating = false;

  pi.registerTool({
    name: STANCE_TOOL,
    label: "CoS stance update",
    description:
      "Update CoS's own working stance from the last two weeks of conversation, using the evidence rules in code. Call it only for the weekly stance prompt or when the owner explicitly asks. It returns whether the stance was updated and which items changed (ids and event kinds only). Tell the owner only what changed; never repeat conversation text. The updated stance applies from the next session start.",
    parameters: Type.Object({}, { additionalProperties: false }),
    async execute(_id, _params, signal, _update, ctx) {
      if (updating) return reply({ status: "already_running" });
      updating = true;
      try {
        const dir = directory();
        if (!dir) throw new Error("no stance directory is configured");
        const at = now();
        const lines = await readLines(
          ctx.sessionManager.getSessionDir(),
          windowStart(undefined, at),
        );
        const result = await runStanceUpdate({
          dir,
          lines,
          infer: makeInfer(ctx, signal),
          now: at,
        });
        return reply({ status: result.status, events: result.events });
      } catch (error) {
        const reason = error instanceof Error ? error.message.slice(0, 200) : "unexpected failure";
        return reply({ status: "failed", error: reason }, true);
      } finally {
        updating = false;
      }
    },
  });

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

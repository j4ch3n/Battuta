import { join } from "node:path";
import type { AgentTool } from "@earendil-works/pi-agent-core";
import {
  createAgentSession,
  DefaultResourceLoader,
  SessionManager,
  type ExtensionFactory,
} from "@earendil-works/pi-coding-agent";
import { captureFetchResult, localCaptureClient } from "../web-capture/index.ts";

// A round is one model turn. Runs end by finishing, or by using up the round budget.
export const ROUND_BUDGET = 15;
let running = false;

const restrictWeb =
  (signal: AbortSignal, onFetchedUrl?: (url: string) => void): ExtensionFactory =>
  (pi) => {
    pi.on("tool_call", (event) => {
      if (event.toolName !== "fetch_content") return;
      const input = event.input;
      if (Object.keys(input).some((key) => key !== "url") || typeof input.url !== "string") {
        return { block: true, reason: "Only a single HTTP(S) URL is allowed" };
      }
      try {
        const url = new URL(input.url);
        if (!["http:", "https:"].includes(url.protocol) || url.username || url.password)
          throw new Error();
      } catch {
        return { block: true, reason: "Only a single HTTP(S) URL is allowed" };
      }
      input.mode = "raw";
      input.redirects = "same-origin";
    });
    pi.on("tool_result", async (event) => {
      if (
        event.toolName === "fetch_content" &&
        !event.isError &&
        typeof event.input.url === "string"
      ) {
        onFetchedUrl?.(event.input.url);
      }
      return captureFetchResult(event, localCaptureClient(), signal, "spark");
    });
  };

export interface SparkWorkerResult {
  roundsUsed: number;
  budgetExhausted: boolean;
}

export async function runSparkWorker(input: {
  mode: "triage" | "explore";
  prompt: string;
  tools: AgentTool[];
  signal: AbortSignal;
  onFetchedUrl?: (url: string) => void;
  // Tool that must conclude the run; on the last round only this tool stays active.
  finishTool?: string;
  roundBudget?: number;
}): Promise<SparkWorkerResult> {
  input.signal.throwIfAborted();
  if (running) throw new Error("Spark worker is already running");
  running = true;
  const cwd = process.cwd();
  const budget = input.roundBudget ?? ROUND_BUDGET;
  let rounds = 0;
  let budgetExhausted = false;
  let isStopped = false;
  let session: Awaited<ReturnType<typeof createAgentSession>>["session"] | undefined;
  let aborting: Promise<void> | undefined;
  const finish = (): SparkWorkerResult => {
    if (input.signal.aborted) throw input.signal.reason ?? new Error("Spark worker aborted");
    return { roundsUsed: rounds, budgetExhausted };
  };
  const stop = () => {
    isStopped = true;
    if (session && !aborting) aborting = session.abort().catch(() => {});
  };
  input.signal.addEventListener("abort", stop, { once: true });
  try {
    const loader = new DefaultResourceLoader({
      cwd,
      agentDir: process.env.PI_CODING_AGENT_DIR ?? join(cwd, ".pi"),
      noExtensions: true,
      noSkills: true,
      noPromptTemplates: true,
      noThemes: true,
      noContextFiles: true,
      systemPrompt:
        "You are Spark, the assistant to CoS. You work in isolation and report only through your tools.",
      appendSystemPrompt: [],
      additionalExtensionPaths:
        input.mode === "explore" ? [join(cwd, ".pi/npm/node_modules/pi-web-access/dist")] : [],
      extensionFactories:
        input.mode === "explore" ? [restrictWeb(input.signal, input.onFetchedUrl)] : [],
    });
    await loader.reload();
    if (isStopped) return finish();
    if (loader.getExtensions().errors.length) throw new Error("Failed to load worker extensions");
    ({ session } = await createAgentSession({
      cwd,
      resourceLoader: loader,
      sessionManager: SessionManager.inMemory(),
      tools: [
        ...input.tools.map((tool) => tool.name),
        ...(input.mode === "explore" ? ["fetch_content"] : []),
      ],
      customTools: input.tools,
    }));
    if (isStopped) return finish();
    await session.bindExtensions({});
    if (input.mode === "explore" && !session.getActiveToolNames().includes("fetch_content")) {
      throw new Error("Web fetch is unavailable");
    }
    session.subscribe((event) => {
      if (event.type !== "turn_end" || isStopped) return;
      rounds++;
      if (rounds === budget - 1 && input.finishTool) {
        session?.setActiveToolsByName([input.finishTool]);
        void session
          ?.steer(
            "This is your final research round. Call finish_exploration now with the best supported result, or discard.",
          )
          .catch(() => {});
      }
      if (rounds >= budget) {
        budgetExhausted = true;
        stop();
      }
    });
    await session.prompt(input.prompt);
    if (isStopped) return finish();
    const last = [...session.messages].reverse().find((message) => message.role === "assistant");
    if (
      last?.role === "assistant" &&
      (last.stopReason === "error" || last.stopReason === "aborted")
    ) {
      throw new Error("Spark worker failed");
    }
    return finish();
  } finally {
    input.signal.removeEventListener("abort", stop);
    try {
      if (session) {
        try {
          await aborting;
        } finally {
          try {
            await session.extensionRunner.emit({ type: "session_shutdown", reason: "quit" });
          } finally {
            if (aborting) await aborting;
            session.dispose();
          }
        }
      }
    } finally {
      running = false;
    }
  }
}

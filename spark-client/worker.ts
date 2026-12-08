import { join } from "node:path";
import type { AgentTool } from "@earendil-works/pi-agent-core";
import {
  createAgentSession,
  DefaultResourceLoader,
  SessionManager,
  type ExtensionFactory,
} from "@earendil-works/pi-coding-agent";

const TIMEOUT_MS = 120_000;
const MAX_TURNS = 20;
let running = false;

const restrictWeb =
  (onFetchedUrl?: (url: string) => void): ExtensionFactory =>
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
    pi.on("tool_result", (event) => {
      if (
        event.toolName === "fetch_content" &&
        !event.isError &&
        typeof event.input.url === "string"
      ) {
        onFetchedUrl?.(event.input.url);
      }
    });
  };

export async function runSparkWorker(input: {
  mode: "triage" | "explore";
  prompt: string;
  tools: AgentTool[];
  signal: AbortSignal;
  onFetchedUrl?: (url: string) => void;
}): Promise<void> {
  input.signal.throwIfAborted();
  if (running) throw new Error("Spark worker is already running");
  running = true;
  const cwd = process.cwd();
  let turns = 0;
  let isStopped = false;
  let session: Awaited<ReturnType<typeof createAgentSession>>["session"] | undefined;
  let aborting: Promise<void> | undefined;
  let rejectRun!: (error: unknown) => void;
  const stopped = new Promise<never>((_, reject) => {
    rejectRun = reject;
  });
  const abort = () => {
    isStopped = true;
    if (session && !aborting) aborting = session.abort().catch(() => {});
    rejectRun(
      input.signal.aborted ? input.signal.reason : new Error("Spark worker exceeded its limit"),
    );
  };
  const timer = setTimeout(abort, TIMEOUT_MS);
  input.signal.addEventListener("abort", abort, { once: true });
  const work = (async () => {
    try {
      const loader = new DefaultResourceLoader({
        cwd,
        agentDir: process.env.PI_CODING_AGENT_DIR ?? join(cwd, ".pi"),
        noExtensions: true,
        noSkills: true,
        noPromptTemplates: true,
        noThemes: true,
        noContextFiles: true,
        systemPrompt: "You are an isolated Spark worker.",
        appendSystemPrompt: [],
        additionalExtensionPaths:
          input.mode === "explore" ? [join(cwd, ".pi/npm/node_modules/pi-web-access/dist")] : [],
        extensionFactories: input.mode === "explore" ? [restrictWeb(input.onFetchedUrl)] : [],
      });
      await loader.reload();
      if (isStopped) return;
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
      if (isStopped) return;
      await session.bindExtensions({});
      if (input.mode === "explore" && !session.getActiveToolNames().includes("fetch_content")) {
        throw new Error("Web fetch is unavailable");
      }
      session.subscribe((event) => {
        if (event.type === "turn_end" && ++turns >= MAX_TURNS) abort();
      });
      if (isStopped) return;
      await session.prompt(input.prompt);
      if (isStopped) return;
      const last = [...session.messages].reverse().find((message) => message.role === "assistant");
      if (
        last?.role === "assistant" &&
        (last.stopReason === "error" || last.stopReason === "aborted")
      ) {
        throw new Error("Spark worker failed");
      }
    } finally {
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
  })();
  try {
    await Promise.race([stopped, work]);
  } finally {
    clearTimeout(timer);
    input.signal.removeEventListener("abort", abort);
  }
}

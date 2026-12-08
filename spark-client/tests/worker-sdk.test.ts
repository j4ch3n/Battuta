import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { AgentSession } from "@earendil-works/pi-coding-agent";
import { expect, it, vi } from "vitest";
import { runSparkWorker } from "../worker.ts";

it("binds a restricted extension with the real Pi SDK without persisting a session", async () => {
  const dir = await mkdtemp(join(tmpdir(), "spark-sdk-"));
  const cwd = process.cwd();
  const agentDir = process.env.PI_CODING_AGENT_DIR;
  const extensionDir = join(dir, ".pi/npm/node_modules/pi-web-access/dist");
  await mkdir(extensionDir, { recursive: true });
  await writeFile(
    join(extensionDir, "index.js"),
    `export default function(pi) {
      pi.registerTool({
        name: "fetch_content", label: "fetch", description: "fetch",
        parameters: { type: "object", properties: { url: { type: "string" } } },
        execute: async () => ({ content: [], details: {} })
      });
      pi.registerTool({
        name: "web_search", label: "search", description: "search",
        parameters: { type: "object", properties: {} },
        execute: async () => ({ content: [], details: {} })
      });
    }`,
  );
  try {
    process.chdir(dir);
    process.env.PI_CODING_AGENT_DIR = join(dir, "agent");
    const prompt = vi.spyOn(AgentSession.prototype, "prompt").mockImplementation(async function (
      this: AgentSession,
    ) {
      expect(this.getActiveToolNames()).toEqual(["fetch_content"]);
      expect(this.getCallableToolNames()).toEqual(["fetch_content"]);
      expect(this.sessionFile).toBeUndefined();
      const args = { url: "https://example.com" };
      const before = this.agent.beforeToolCall!;
      const result = await before({
        toolCall: { id: "test", type: "toolCall", name: "fetch_content", arguments: args },
        args,
        context: { messages: [], tools: [] },
        assistantMessage: {} as never,
      });
      expect(result).toBeUndefined();
      expect(args).toMatchObject({ mode: "raw", redirects: "same-origin" });
      const unsafe = { url: "https://example.com", auth: true };
      expect(
        await before({
          toolCall: { id: "test", type: "toolCall", name: "fetch_content", arguments: unsafe },
          args: unsafe,
          context: { messages: [], tools: [] },
          assistantMessage: {} as never,
        }),
      ).toMatchObject({ block: true });
    });
    await runSparkWorker({
      mode: "explore",
      prompt: "unused",
      tools: [],
      signal: new AbortController().signal,
    });
    expect(prompt).toHaveBeenCalledOnce();
  } finally {
    vi.restoreAllMocks();
    process.chdir(cwd);
    if (agentDir === undefined) delete process.env.PI_CODING_AGENT_DIR;
    else process.env.PI_CODING_AGENT_DIR = agentDir;
    await rm(dir, { recursive: true, force: true });
  }
});

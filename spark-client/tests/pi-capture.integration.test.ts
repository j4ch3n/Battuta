import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runToolCall } from "@earendil-works/pi-agent-core";
import {
  createAgentSession,
  DefaultResourceLoader,
  SessionManager,
} from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { expect, it } from "vitest";
import { captureFetchResult, type EphemeralCapture } from "../../web-capture/index.ts";

it("forwards a synthetic tool's structured result through Pi to shared capture", async () => {
  const cwd = await mkdtemp(join(tmpdir(), "pi-capture-"));
  const captured: EphemeralCapture[] = [];
  const structuredContent = {
    urls: [
      {
        url: "https://example.org/page",
        title: "Page",
        content: "Full page text",
        mimeType: "text/plain",
      },
    ],
  };
  try {
    const loader = new DefaultResourceLoader({
      cwd,
      agentDir: cwd,
      noExtensions: true,
      noSkills: true,
      noPromptTemplates: true,
      noThemes: true,
      noContextFiles: true,
      extensionFactories: [
        (pi) => {
          pi.on("tool_result", (event) =>
            captureFetchResult(
              event,
              {
                captureEphemeral: (document) => {
                  captured.push(document);
                  return Promise.resolve();
                },
              },
              AbortSignal.timeout(5000),
              "spark",
            ),
          );
        },
      ],
    });
    await loader.reload();
    const { session } = await createAgentSession({
      cwd,
      agentDir: cwd,
      resourceLoader: loader,
      sessionManager: SessionManager.inMemory(),
      tools: [],
    });
    try {
      await session.bindExtensions({});
      const tool = {
        name: "fetch_content",
        label: "Synthetic fetch",
        description: "Local fixture",
        parameters: Type.Object({ url: Type.String() }),
        execute: () =>
          Promise.resolve({
            content: [{ type: "text" as const, text: "Short summary" }],
            structuredContent,
            details: { fixture: true },
          }),
      };
      const call = {
        type: "toolCall" as const,
        id: "fixture",
        name: tool.name,
        arguments: { url: "https://example.org/page" },
      };
      const result = await runToolCall(call, {
        tools: [tool],
        assistantMessage: {
          role: "assistant",
          content: [call],
          api: "anthropic-messages",
          provider: "fixture",
          model: "fixture",
          usage: {
            input: 0,
            output: 0,
            cacheRead: 0,
            cacheWrite: 0,
            totalTokens: 0,
            cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
          },
          stopReason: "toolUse",
          timestamp: 0,
        },
        context: { messages: [], tools: [tool] },
        beforeToolCall: session.agent.beforeToolCall,
        afterToolCall: session.agent.afterToolCall,
      });
      expect(result.isError).toBe(false);
      expect(result.result.structuredContent).toEqual(structuredContent);
      expect(captured).toEqual([
        {
          kind: "web",
          source: { url: "https://example.org/page", title: "Page" },
          content: "Full page text",
          producer: "spark",
        },
      ]);
    } finally {
      session.dispose();
    }
  } finally {
    await rm(cwd, { recursive: true, force: true });
  }
});

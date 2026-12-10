import assert from "node:assert/strict";
import { runToolCall } from "../../../spark-client/node_modules/@earendil-works/pi-agent-core/dist/index.js";
import {
  createAgentSession,
  DefaultResourceLoader,
  SessionManager,
} from "../../../memory-client/node_modules/@earendil-works/pi-coding-agent/dist/index.js";
import { Type } from "../../../memory-client/node_modules/typebox/build/index.mjs";
import memoryClient from "../../../memory-client/index.ts";

const signal = AbortSignal.timeout(10000);
const url = "https://example.org/research?token=secret&topic=memory#fragment";
const content = "Quasars illuminate the distant universe.";
const cwd = process.env.TEST_WORKSPACE;
const loader = new DefaultResourceLoader({
  cwd,
  agentDir: cwd,
  noExtensions: true,
  noSkills: true,
  noPromptTemplates: true,
  noThemes: true,
  noContextFiles: true,
  extensionFactories: [memoryClient],
});
await loader.reload();
assert.deepEqual(loader.getExtensions().errors, []);
const { session } = await createAgentSession({
  cwd,
  agentDir: cwd,
  resourceLoader: loader,
  sessionManager: SessionManager.inMemory(),
  tools: [],
});
try {
  const structuredContent = { urls: [{ url, title: "Research", content, mimeType: "text/plain" }] };
  const tool = {
    name: "fetch_content",
    label: "Synthetic fetch",
    description: "Local fixture",
    parameters: Type.Object({ url: Type.String(), mode: Type.String() }),
    execute: () =>
      Promise.resolve({
        content: [{ type: "text", text: "Short summary" }],
        structuredContent,
        details: {},
      }),
  };
  const call = {
    type: "toolCall",
    id: "fixture",
    name: tool.name,
    arguments: { url, mode: "raw" },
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
    signal,
  });
  assert.equal(result.isError, false);
  assert.deepEqual(result.result.structuredContent, structuredContent);
} finally {
  session.dispose();
}

const base = new URL(process.env.BATTUTA_MEMORY_URL);
const headers = {
  "content-type": "application/json",
  accept: "application/json, text/event-stream",
  "mcp-protocol-version": "2025-06-18",
};
for (const path of ["/mcp", "/mcp/read"]) {
  const endpoint = new URL(path, base);
  let session;
  if (path === "/mcp") {
    const init = await fetch(endpoint, {
      method: "POST",
      headers,
      signal,
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        method: "initialize",
        params: {
          protocolVersion: "2025-06-18",
          capabilities: {},
          clientInfo: { name: "test", version: "1" },
        },
      }),
    });
    assert.equal(init.status, 200);
    session = init.headers.get("mcp-session-id");
    assert.ok(session);
    const initialized = await fetch(endpoint, {
      method: "POST",
      headers: { ...headers, "mcp-session-id": session },
      signal,
      body: JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }),
    });
    assert.equal(initialized.status, 202);
  }
  const response = await fetch(endpoint, {
    method: "POST",
    headers: { ...headers, ...(session ? { "mcp-session-id": session } : {}) },
    signal,
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: 2,
      method: "tools/call",
      params: { name: "memory_recall", arguments: { query: "quasars", limit: 8 } },
    }),
  });
  assert.equal(response.status, 200);
  const payload = (await response.json()).result.structuredContent;
  assert.equal(payload.ok, true);
  assert.equal(payload.data.status, "ok");
  assert.deepEqual(payload.data.sources, { memories: "ok", ephemeral: "ok" });
  assert.deepEqual(
    payload.data.ephemeral.map(({ title, url: source, text }) => ({ title, source, text })),
    [
      {
        title: "Research",
        source: "https://example.org/research?token=%5Bredacted%5D&topic=memory",
        text: content,
      },
    ],
  );
}

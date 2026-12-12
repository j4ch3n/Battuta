// Drives the real web-capture client and the memory HTTP/MCP contract. No Pi session or third-party packages.
import assert from "node:assert/strict";
import { captureFetchResult, localCaptureClient } from "../../../web-capture/index.ts";

const signal = AbortSignal.timeout(10000);
const url = "https://example.org/research?token=secret&topic=memory#fragment";
const content = "Quasars illuminate the distant universe.";

// The shape of a successful fetch_content tool_result, as the web-access plugin returns it.
const event = {
  toolName: "fetch_content",
  input: { url, mode: "raw" },
  content: [{ type: "text", text: "Short summary" }],
  structuredContent: { urls: [{ url, title: "Research", content, mimeType: "text/plain" }] },
  details: {},
  isError: false,
};
const notice = await captureFetchResult(event, localCaptureClient(), signal, "cos");
assert.equal(notice, undefined, "a stored fetch returns no notice");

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
      params: {
        name: "memory_search",
        arguments: { intent: "quasars", queries: ["quasars"], entities: ["quasars"] },
      },
    }),
  });
  assert.equal(response.status, 200);
  const payload = (await response.json()).result.structuredContent;
  assert.equal(payload.ok, true);
  assert.equal(payload.data.status, "ok");
  assert.deepEqual(payload.data.sources, { memories: "ok", ephemeral: "ok" });
  assert.deepEqual(
    payload.data.results
      .filter((result) => result.source === "ephemeral")
      .map(({ item: { title, url: source, text } }) => ({ title, source, text })),
    [
      {
        title: "Research",
        source: "https://example.org/research?token=%5Bredacted%5D&topic=memory",
        text: content,
      },
    ],
  );
}

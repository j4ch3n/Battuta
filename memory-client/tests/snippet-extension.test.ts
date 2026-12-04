import { afterEach, describe, expect, it, vi } from "vitest";
import type { MemoryApi } from "../mcp-client.ts";
import snippets from "../snippet-extension.ts";
import { fakePi } from "./cos-stance-fixtures.ts";

type Injected = { message?: { customType: string; content: string } } | undefined;
const hit = (score: number) => ({
  id: "abc123def456",
  title: "Small steps",
  origin: "https://x.test/a",
  summary: "Break work into small steps.",
  score,
  matched: { kind: "useful_when", text: "an agent keeps breaking the build" },
});

function setup(search: () => Promise<unknown>) {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { pi, handlers, tools } = fakePi();
  const call = vi.fn(search);
  const client: MemoryApi = { call, uploadArchive: vi.fn() };
  const close = vi.fn(() => Promise.resolve());
  const doc = vi.fn(() =>
    Promise.resolve({ call: vi.fn(() => Promise.reject(new Error("no such doc"))), close }),
  );
  snippets(pi, { snippets: client, doc, complete: () => () => Promise.resolve("{}") });
  const ctx = { ui: { setStatus: vi.fn() }, sessionManager: { getSessionId: () => "s1" } };
  const start = (messageType: string, prompt = "the agent keeps breaking the build") =>
    handlers.get("before_agent_start")!(
      { messageType, prompt, systemPromptOptions: { sections: {} } },
      ctx,
    ) as Promise<Injected>;
  return { start, tools, call, close, ctx };
}

afterEach(() => vi.unstubAllEnvs());

describe("snippet recall", () => {
  it("injects a hidden snippet context above the threshold", async () => {
    const { start } = setup(() => Promise.resolve({ results: [hit(0.9)] }));
    const result = await start("user");
    expect(result?.message?.customType).toBe("snippet-context");
    expect(result?.message?.content).toContain("abc123def456");
  });

  it("stays silent below the threshold", async () => {
    const { start } = setup(() => Promise.resolve({ results: [hit(0.1)] }));
    expect(await start("user")).toBeUndefined();
  });

  it("does not search for mail or scheduled prompts", async () => {
    const { start, call } = setup(() => Promise.resolve({ results: [hit(0.9)] }));
    expect(await start("custom")).toBeUndefined();
    expect(call).not.toHaveBeenCalled();
  });

  it("never blocks the reply when the snippet service is down", async () => {
    const { start, ctx } = setup(() => Promise.reject(new TypeError("fetch failed")));
    expect(await start("user")).toBeUndefined();
    expect(ctx.ui.setStatus).toHaveBeenCalledWith("snippets", "Snippets unavailable");
  });
});

describe("snippet tools", () => {
  it("are registered for CoS only", () => {
    vi.stubEnv("AGENT_ROLE", "manager");
    const { pi, tools } = fakePi();
    snippets(pi, { snippets: { call: vi.fn(), uploadArchive: vi.fn() } });
    expect(tools.size).toBe(0);
  });

  it("report a failed save and close the document session", async () => {
    const { tools, close } = setup(() => Promise.resolve({}));
    const result = (await tools
      .get("snippet_save")!
      .execute(
        "id",
        { doc_id: "0123456789abcdef", origin: "https://x.test/a" },
        undefined,
        undefined,
        {},
      )) as { isError: boolean; content: { text: string }[] };
    expect(result.isError).toBe(true);
    expect(JSON.parse(result.content[0].text)).toMatchObject({ status: "failed" });
    expect(close).toHaveBeenCalledOnce();
  });
});

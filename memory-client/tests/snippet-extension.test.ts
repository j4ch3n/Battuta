import { afterEach, describe, expect, it, vi } from "vitest";
import type { MemoryApi } from "../mcp-client.ts";
import snippets from "../snippet-extension.ts";
import { fakePi } from "./cos-stance-fixtures.ts";

function setup(search: () => Promise<unknown>) {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { pi, tools } = fakePi();
  const call = vi.fn(search);
  const client: MemoryApi = { call, uploadArchive: vi.fn() };
  const close = vi.fn(() => Promise.resolve());
  const doc = vi.fn(() =>
    Promise.resolve({ call: vi.fn(() => Promise.reject(new Error("no such doc"))), close }),
  );
  snippets(pi, { snippets: client, doc, complete: () => () => Promise.resolve("{}") });
  return { tools, call, close };
}

afterEach(() => vi.unstubAllEnvs());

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

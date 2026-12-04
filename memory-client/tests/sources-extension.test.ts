import { afterEach, describe, expect, it, vi } from "vitest";
import sources, { type SourcesDeps } from "../sources-extension.ts";
import { fakePi } from "./cos-stance-fixtures.ts";

const PAGE = "the full page text";

function deps(fetchError = false) {
  const close = vi.fn(() => Promise.resolve());
  const session = (texts: string[], isError: boolean) => () =>
    Promise.resolve({ call: vi.fn(() => Promise.resolve({ texts, isError })), close });
  const web = vi.fn(session(fetchError ? ["Error: blocked"] : [PAGE], fetchError));
  const doc = vi.fn(
    session([JSON.stringify({ doc_id: "0123456789abcdef", output_dir: "/d" })], false),
  );
  return { deps: { web, doc } as SourcesDeps, close };
}

async function run(fetchError = false) {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { pi, tools } = fakePi();
  const fake = deps(fetchError);
  sources(pi, fake.deps);
  const result = (await tools
    .get("source_keep")!
    .execute("id", { url: "https://x.test/a" }, undefined)) as {
    isError: boolean;
    content: { text: string }[];
  };
  return { result, close: fake.close };
}

afterEach(() => vi.unstubAllEnvs());

describe("source_keep", () => {
  it.each(["manager", "worker", undefined])("is not registered for role %s", (role) => {
    vi.stubEnv("AGENT_ROLE", role);
    const { pi, tools } = fakePi();
    sources(pi, deps().deps);
    expect(tools.size).toBe(0);
  });

  it("returns the doc_id without the page text and closes both sessions", async () => {
    const { result, close } = await run();
    expect(result.isError).toBe(false);
    expect(JSON.parse(result.content[0].text)).toMatchObject({
      status: "kept",
      doc_id: "0123456789abcdef",
      chars: PAGE.length,
    });
    expect(result.content[0].text).not.toContain(PAGE);
    expect(close).toHaveBeenCalledTimes(2);
  });

  it("reports a failed fetch as an error and still closes the sessions", async () => {
    const { result, close } = await run(true);
    expect(result.isError).toBe(true);
    expect(JSON.parse(result.content[0].text)).toMatchObject({
      status: "failed",
      code: "fetch_failed",
    });
    expect(close).toHaveBeenCalledTimes(2);
  });
});

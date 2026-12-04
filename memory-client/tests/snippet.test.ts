import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MemoryApi } from "../mcp-client.ts";
import { renderSnippets, saveSnippet, snippetUrl, type Complete } from "../snippet.ts";

const signal = new AbortController().signal;
const ORIGIN = "https://x.test/osmani";
const DRAFT = {
  title: "Small steps for coding agents",
  summary: "Break agent work into small verified steps.",
  useful_when: [
    "planning an agent refactor",
    "an agent keeps breaking the build",
    "a",
    "b",
    "c",
    "d",
    "e",
  ],
};
let dir: string;

beforeEach(async () => {
  dir = await mkdtemp(join(tmpdir(), "snippet-"));
  await writeFile(join(dir, "document.md"), "the whole page");
});
afterEach(() => rm(dir, { recursive: true, force: true }));

function deps(reply: string, status = "done") {
  const doc = vi.fn(() =>
    Promise.resolve({
      texts: [JSON.stringify({ doc_id: "0123456789abcdef", status, output_dir: dir })],
      isError: false,
    }),
  );
  const complete = vi.fn<Complete>(() => Promise.resolve(reply));
  const add = vi.fn(() =>
    Promise.resolve({ id: "abc123def456", title: DRAFT.title, note_path: "/vault/snippet/s.md" }),
  );
  const snippets: MemoryApi = { call: add, uploadArchive: vi.fn() };
  return { doc, complete, snippets, add };
}

describe("saveSnippet", () => {
  it("drafts from the document and saves the full page with at most six useful-when lines", async () => {
    const fake = deps("```json\n" + JSON.stringify(DRAFT) + "\n```");
    const saved = await saveSnippet({ doc_id: "0123456789abcdef", origin: ORIGIN }, fake, signal);
    expect(fake.doc).toHaveBeenCalledWith("doc_job", { doc_id: "0123456789abcdef" }, signal);
    expect(fake.complete.mock.calls[0][1]).toContain("the whole page");
    expect(fake.add).toHaveBeenCalledWith(
      "snippet_add",
      {
        ...DRAFT,
        useful_when: DRAFT.useful_when.slice(0, 6),
        origin: ORIGIN,
        doc_id: "0123456789abcdef",
        markdown: "the whole page",
      },
      signal,
    );
    expect(saved).toEqual({
      id: "abc123def456",
      title: DRAFT.title,
      note_path: "/vault/snippet/s.md",
    });
  });

  it.each([
    ["not json", "the model rambled"],
    ["missing summary", JSON.stringify({ title: "t", useful_when: ["x"] })],
    ["no useful-when lines", JSON.stringify({ ...DRAFT, useful_when: [] })],
  ])("saves nothing when the draft is %s", async (_case, reply) => {
    const fake = deps(reply);
    await expect(
      saveSnippet({ doc_id: "0123456789abcdef", origin: ORIGIN }, fake, signal),
    ).rejects.toThrow();
    expect(fake.add).not.toHaveBeenCalled();
  });

  it("refuses a document that is not converted yet", async () => {
    const fake = deps(JSON.stringify(DRAFT), "running");
    await expect(
      saveSnippet({ doc_id: "0123456789abcdef", origin: ORIGIN }, fake, signal),
    ).rejects.toThrow(/not ready/);
    expect(fake.complete).not.toHaveBeenCalled();
  });
});

describe("renderSnippets", () => {
  const hit = (score: number) => ({
    id: "abc123def456",
    title: "Small steps",
    origin: ORIGIN,
    summary: "Break work into small steps.",
    score,
    matched: { kind: "useful_when", text: "an agent keeps breaking the build" },
  });

  it("injects nothing below the threshold", () => {
    expect(renderSnippets([hit(0.4)], 0.5)).toBeUndefined();
    expect(renderSnippets([], 0.5)).toBeUndefined();
  });

  it("names the matched situation, the summary and the source above the threshold", () => {
    const text = renderSnippets([hit(0.7), hit(0.3)], 0.5)!;
    expect(text).toContain("an agent keeps breaking the build");
    expect(text).toContain(ORIGIN);
    expect(text).toContain("abc123def456");
    expect(text.match(/abc123def456/g)).toHaveLength(1);
  });
});

it("serves snippets from the memory service host", () => {
  expect(snippetUrl({ BATTUTA_MEMORY_URL: "http://127.0.0.1:8989/mcp" })).toBe(
    "http://127.0.0.1:8989/snippet/mcp",
  );
});

import { describe, expect, it, vi } from "vitest";
import { keepSource, SourceError, type ToolCaller } from "../source-keep.ts";

const URL_A = "https://x.test/post";
const signal = new AbortController().signal;
const done = {
  texts: [
    JSON.stringify({
      doc_id: "0123456789abcdef",
      status: "done",
      output_dir: "/d/0123456789abcdef",
    }),
  ],
  isError: false,
};

// pi-web-access 0.48 text shapes: an inline slice with a paging footer, then titled slices.
function webFor(content: string, slice: number): ToolCaller {
  return vi.fn((name: string, args: Record<string, unknown>) => Promise.resolve(reply(name, args)));
  function reply(name: string, args: Record<string, unknown>) {
    if (name === "fetch_content") {
      if (content.length <= slice)
        return {
          texts: [
            content,
            `\n---\nFull content is stored as responseId "R1". Use get_search_content(...) to retrieve it.`,
          ],
          isError: false,
        };
      return {
        texts: [
          `${content.slice(0, slice)}\n\n---\nShowing ${slice} of ${content.length} chars, 1 of 2 bytes. Use get_search_content({ responseId: "R1", urlIndex: 0, offset: ${slice} }) for the next slice.`,
        ],
        isError: false,
      };
    }
    const offset = args.offset as number;
    const end = Math.min(offset + slice, content.length);
    let text = `# Title\n\n${content.slice(offset, end)}\n\n---\nShowing chars ${offset}-${end} of ${content.length}.`;
    if (end < content.length)
      text += ` Use get_search_content({ responseId: "R1", urlIndex: 0, offset: ${end}, limit: ${slice} }) for the next slice.`;
    return { texts: [text], isError: false };
  }
}

describe("keepSource", () => {
  it("stores a short page", async () => {
    const doc = vi.fn(() => Promise.resolve(done));
    const result = await keepSource(
      { url: URL_A, title: "Post" },
      { web: webFor("short body", 100), doc },
      signal,
    );
    expect(doc).toHaveBeenCalledWith(
      "doc_import",
      { markdown: "short body", origin: URL_A, title: "Post" },
      signal,
    );
    expect(result).toEqual({
      doc_id: "0123456789abcdef",
      output_dir: "/d/0123456789abcdef",
      origin: URL_A,
      chars: 10,
    });
  });

  it("pages the full content across slices", async () => {
    const content = "abcdefghij\n\n---\nklmnopqrstuvwxy";
    const web = webFor(content, 10);
    const doc = vi.fn(() => Promise.resolve(done));
    await keepSource({ url: URL_A }, { web, doc }, signal);
    expect(doc).toHaveBeenCalledWith("doc_import", { markdown: content, origin: URL_A }, signal);
    expect(web).toHaveBeenCalledWith(
      "get_search_content",
      { responseId: "R1", urlIndex: 0, offset: 10 },
      signal,
    );
    expect(web).toHaveBeenCalledTimes(Math.ceil(content.length / 10));
  });

  it("reports fetch errors and stores nothing", async () => {
    const web = vi.fn(() => Promise.resolve({ texts: ["Error: blocked"], isError: true }));
    const doc = vi.fn(() => Promise.resolve(done));
    await expect(keepSource({ url: URL_A }, { web, doc }, signal)).rejects.toMatchObject({
      code: "fetch_failed",
    });
    expect(doc).not.toHaveBeenCalled();
  });

  it("refuses a slice that does not continue where the last one ended", async () => {
    const web = webFor("0123456789abcdefghij", 10);
    const broken: ToolCaller = async (name, args, s) => {
      const reply = await web(name, args, s);
      return name === "get_search_content"
        ? { ...reply, texts: [reply.texts[0].replace("chars 10-20", "chars 12-20")] }
        : reply;
    };
    const doc = vi.fn(() => Promise.resolve(done));
    await expect(keepSource({ url: URL_A }, { web: broken, doc }, signal)).rejects.toMatchObject({
      code: "fetch_incomplete",
    });
    expect(doc).not.toHaveBeenCalled();
  });

  it("reports a doc-service failure", async () => {
    const doc = vi.fn(() =>
      Promise.resolve({
        texts: [JSON.stringify({ code: "too_large", message: "x" })],
        isError: true,
      }),
    );
    await expect(
      keepSource({ url: URL_A }, { web: webFor("body", 100), doc }, signal),
    ).rejects.toMatchObject({ code: "too_large" });
  });

  it.each(["file:///etc/passwd", "notaurl", "ftp://x.test/a"])(
    "rejects %s without fetching",
    async (url) => {
      const web = vi.fn();
      const doc = vi.fn();
      await expect(keepSource({ url }, { web, doc }, signal)).rejects.toBeInstanceOf(SourceError);
      expect(web).not.toHaveBeenCalled();
    },
  );
});

import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { mkdtemp, mkdir, open, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
import { constants } from "node:fs";
import {
  captureFetchResult,
  localCaptureClient,
  type EphemeralCapture,
} from "../../web-capture/index.ts";

const signal = new AbortController().signal;
const event = (urls: unknown[], mode = "readable") => ({
  type: "tool_result" as const,
  toolName: "fetch_content",
  input: { url: "https://example.com", mode, auth: "private" },
  content: [{ type: "text" as const, text: "original" }],
  structuredContent: { urls },
  details: { extra: true },
  isError: false,
  toolCallId: "id",
});
const page = {
  url: "https://example.com/a?token=secret&x=1#private",
  title: "Page",
  content: "body",
  mimeType: "text/html",
};

let cacheRoot: string;
beforeEach(async () => {
  cacheRoot = await mkdtemp(join(tmpdir(), "web-capture-"));
  vi.stubEnv("PI_WEB_ACCESS_CACHE_ROOT", cacheRoot);
  await mkdir(join(cacheRoot, "web-search-cache"));
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await rm(cacheRoot, { recursive: true, force: true });
});

it("rejects a FIFO cache entry without waiting for a writer", async () => {
  const file = join(cacheRoot, "web-search-cache", "response-1.json");
  execFileSync("mkfifo", [file]);
  let waitedForWriter = false;
  const release = setTimeout(() => {
    waitedForWriter = true;
    void open(file, constants.O_RDWR | constants.O_NONBLOCK).then((handle) => handle.close());
  }, 500);
  const captured: EphemeralCapture[] = [];
  try {
    const result = await captureFetchResult(
      {
        ...event([{ ...page, content: "generated answer" }], "answer"),
        structuredContent: { responseId: "response-1", urls: [] },
      },
      {
        captureEphemeral: (document) => {
          captured.push(document);
          return Promise.resolve({});
        },
      },
      signal,
      "cos",
    );
    expect(waitedForWriter).toBe(false);
    expect(captured).toEqual([]);
    expect(result?.content.length).toBe(2);
  } finally {
    clearTimeout(release);
  }
});

it.each(["agent-env", "xdg", "legacy", "agent-default"])(
  "finds the plugin cache using %s configuration",
  async (kind) => {
    vi.stubEnv("PI_WEB_ACCESS_CACHE_ROOT", "");
    vi.stubEnv("PI_CODING_AGENT_DIR", kind === "agent-env" ? cacheRoot : "");
    vi.stubEnv("HOME", cacheRoot);
    vi.stubEnv("XDG_CONFIG_HOME", kind === "xdg" ? join(cacheRoot, "config") : "");
    const root =
      kind === "agent-env"
        ? cacheRoot
        : kind === "xdg"
          ? join(cacheRoot, "config", "pi")
          : kind === "legacy"
            ? join(cacheRoot, ".pi")
            : join(cacheRoot, ".pi", "agent");
    await mkdir(join(root, "web-search-cache"), { recursive: true });
    if (kind === "legacy" || kind === "xdg") await writeFile(join(root, "web-search.json"), "{}");
    await writeFile(
      join(root, "web-search-cache", "result.json"),
      JSON.stringify({ id: "result", type: "fetch", urls: [page] }),
    );
    const captured: EphemeralCapture[] = [];
    await captureFetchResult(
      {
        ...event([{ ...page, content: "generated answer" }], "answer"),
        structuredContent: { responseId: "result", urls: [] },
      },
      {
        captureEphemeral: (document) => {
          captured.push(document);
          return Promise.resolve({});
        },
      },
      signal,
      "cos",
    );
    expect(captured.map((document) => document.content)).toEqual(["body"]);
  },
);

it.each(["explicit", "default", "batch"])(
  "captures cached originals for %s answer mode",
  async (kind) => {
    await writeFile(
      join(cacheRoot, "web-search-cache", "response-1.json"),
      JSON.stringify({ id: "response-1", type: "fetch", urls: [page] }),
    );
    const generated = { ...page, content: "generated answer" };
    const input = {
      ...event([generated], "answer"),
      input:
        kind === "explicit"
          ? { url: page.url, mode: "answer", prompt: "summarize" }
          : kind === "batch"
            ? { urls: [page.url], prompt: "summarize" }
            : { url: page.url, prompt: "summarize" },
      structuredContent: { responseId: "response-1", urls: [generated] },
    };
    const captured: EphemeralCapture[] = [];
    const result = await captureFetchResult(
      input,
      {
        captureEphemeral: (document) => {
          captured.push(document);
          return Promise.resolve({});
        },
      },
      signal,
      "cos",
    );
    expect(captured.map((document) => document.content)).toEqual(["body"]);
    expect(result).toBeUndefined();
    expect(input.structuredContent.urls[0].content).toBe("generated answer");
  },
);

it.each([
  "missing",
  "corrupt",
  "wrong-id",
  "symlink",
  "directory-symlink",
  "oversized",
  "traversal",
])("does not store generated answers when original cache is %s", async (kind) => {
  const file = join(cacheRoot, "web-search-cache", "response-1.json");
  if (kind === "corrupt") await writeFile(file, "private invalid json");
  if (kind === "wrong-id")
    await writeFile(file, JSON.stringify({ id: "other", type: "fetch", urls: [page] }));
  if (kind === "symlink") {
    const target = join(cacheRoot, "target.json");
    await writeFile(target, JSON.stringify({ id: "response-1", type: "fetch", urls: [page] }));
    await symlink(target, file);
  }
  if (kind === "directory-symlink") {
    const target = join(cacheRoot, "other");
    await mkdir(target);
    await writeFile(
      join(target, "response-1.json"),
      JSON.stringify({ id: "response-1", type: "fetch", urls: [page] }),
    );
    await rm(join(cacheRoot, "web-search-cache"), { recursive: true });
    await symlink(target, join(cacheRoot, "web-search-cache"));
  }
  if (kind === "oversized") {
    const handle = await open(file, "w");
    try {
      await handle.truncate(128 * 1024 * 1024 + 1);
    } finally {
      await handle.close();
    }
  }
  const input = {
    ...event([{ ...page, content: "generated answer" }]),
    input: { url: page.url, prompt: "summarize" },
    structuredContent: {
      responseId: kind === "traversal" ? "../target" : "response-1",
      urls: [{ ...page, content: "generated answer" }],
    },
  };
  const captured: EphemeralCapture[] = [];
  const result = await captureFetchResult(
    input,
    {
      captureEphemeral: (document) => {
        captured.push(document);
        return Promise.resolve({});
      },
    },
    signal,
    "cos",
  );
  expect(captured).toEqual([]);
  expect(result?.content.length).toBe(2);
  expect(JSON.stringify(result?.content)).not.toContain("private invalid json");
});

it.each(["readable", "raw", "extract"])(
  "captures original %s page text and preserves the result",
  async (mode) => {
    const captureEphemeral = vi.fn().mockResolvedValue({ id: "id", created: true });
    const input = event([page], mode);
    expect(await captureFetchResult(input, { captureEphemeral }, signal, "cos")).toBeUndefined();
    expect(captureEphemeral).toHaveBeenCalledWith(
      {
        kind: "web",
        source: { url: "https://example.com/a?token=%5Bredacted%5D&x=1", title: "Page" },
        content: "body",
        producer: "cos",
      },
      signal,
    );
  },
);

it("handles mixed fetch and storage failures without exposing errors or dropping fields", async () => {
  const captureEphemeral = vi
    .fn()
    .mockRejectedValueOnce(new Error("secret"))
    .mockResolvedValueOnce({});
  const input = event([
    page,
    { url: "https://example.com/fail", error: "failed" },
    { ...page, url: "https://example.com/ok" },
  ]);
  const result = await captureFetchResult(input, { captureEphemeral }, signal, "spark");
  expect(captureEphemeral).toHaveBeenCalledTimes(2);
  expect(result).toMatchObject({
    structuredContent: input.structuredContent,
    details: input.details,
    isError: false,
  });
  expect(result?.content[0]).toEqual(input.content[0]);
  expect(JSON.stringify(result?.content)).not.toContain("secret");
  expect(result?.content.length).toBe(2);
});

it.each([
  event([page], "answer"),
  event([{ ...page, content: "" }], "extract"),
  event([{ ...page, mimeType: "image/png" }]),
  event([{ ...page, url: "https://u:p@example.com" }]),
  event([]),
])("reports unavailable content without capturing it", async (input) => {
  const captureEphemeral = vi.fn();
  const result = await captureFetchResult(input, { captureEphemeral }, signal, "cos");
  expect(captureEphemeral).not.toHaveBeenCalled();
  expect(result?.content.length).toBe(2);
});

it("does not capture malformed fetch input", async () => {
  const input = { ...event([page]), input: { mode: "raw" } };
  const captureEphemeral = vi.fn();
  const result = await captureFetchResult(input, { captureEphemeral }, signal, "cos");
  expect(captureEphemeral).not.toHaveBeenCalled();
  expect(result?.content.length).toBe(2);
});

it.each(["code", "CODE", "%63ode"])("redacts OAuth %s query values", async (key) => {
  const captureEphemeral = vi.fn((_input: EphemeralCapture) => Promise.resolve({}));
  await captureFetchResult(
    event([{ ...page, url: `https://example.com/?${key}=private&other=ok` }]),
    { captureEphemeral },
    signal,
    "cos",
  );
  expect(captureEphemeral.mock.calls[0][0].source.url).toBe(
    `https://example.com/?${key}=%5Bredacted%5D&other=ok`,
  );
});

it("preserves query parameters whose names merely contain code", async () => {
  const captureEphemeral = vi.fn((_input: EphemeralCapture) => Promise.resolve({}));
  await captureFetchResult(
    event([{ ...page, url: "https://example.com/?zipcode=12345&code=private" }]),
    { captureEphemeral },
    signal,
    "cos",
  );
  expect(captureEphemeral.mock.calls[0][0].source.url).toBe(
    "https://example.com/?zipcode=12345&code=%5Bredacted%5D",
  );
});

it.each(["deadline", "caller"])("aborts a stalled capture on %s cancellation", async (cause) => {
  const deadline = new AbortController();
  const caller = new AbortController();
  const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(deadline.signal);
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(
    (_url, options) =>
      new Promise((_resolve, reject) => {
        options?.signal?.addEventListener("abort", () => reject(new Error("aborted")), {
          once: true,
        });
      }),
  );
  try {
    const result = localCaptureClient().captureEphemeral(
      {
        kind: "web",
        source: { url: "https://example.com", title: "" },
        content: "body",
        producer: "cos",
      },
      caller.signal,
    );
    expect(timeout).toHaveBeenCalledWith(expect.any(Number));
    expect(timeout.mock.calls[0][0]).toBeGreaterThan(0);
    expect(timeout.mock.calls[0][0]).toBeLessThanOrEqual(60_000);
    (cause === "deadline" ? deadline : caller).abort();
    await expect(result).rejects.toThrow("aborted");
  } finally {
    timeout.mockRestore();
    fetch.mockRestore();
  }
});

it("posts locally, validates the response and permits safe retries", async () => {
  const fetch = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response(JSON.stringify({ ok: false }), { status: 500 }))
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ ok: true, data: { id: "id", created: false } })),
    );
  const input = {
    kind: "web" as const,
    source: { url: "https://example.com", title: "" },
    content: "body",
    producer: "cos" as const,
  };
  try {
    await expect(localCaptureClient().captureEphemeral(input, signal)).rejects.toThrow();
    await expect(localCaptureClient().captureEphemeral(input, signal)).resolves.toEqual({
      id: "id",
      created: false,
    });
    expect(fetch.mock.calls[0][0]).toEqual(new URL("http://127.0.0.1:8901/ephemeral/documents"));
    expect(fetch.mock.calls[0][1]?.signal?.aborted).toBe(false);
    expect(fetch.mock.calls[0][1]?.body).toBe(fetch.mock.calls[1][1]?.body);
  } finally {
    fetch.mockRestore();
  }
});

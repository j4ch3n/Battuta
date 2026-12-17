import { describe, expect, it, vi } from "vitest";
import Gateway from "../src/index";
import { env, exports as workerExports } from "cloudflare:workers";

it("returns an empty 404 for HTTP requests to the RPC gateway", async () => {
  const gateway = workerExports.default({ props: { appId: "app-a" } });
  const response = await gateway.fetch("https://gateway.invalid/listFiles");
  expect(response.status).toBe(404);
  expect(await response.text()).toBe("");
});

describe("gateway props", () => {
  it.each([undefined, null, {}, { appId: "" }, { appId: "App" }, { appId: 1 }])(
    "rejects invalid props before calling Drive: %j",
    async (props) => {
      const fetch = vi.fn();
      const gateway = new Gateway(
        { props } as never,
        { GOOGLE_DRIVE: { fetch }, ROOT_FOLDER_ID: "root" } as never,
      );
      const calls = [
        () => gateway.listFiles(),
        () => gateway.statFile("x"),
        () => gateway.downloadFile("x"),
        () => gateway.uploadFile("x", new ReadableStream(), "text/plain"),
        () => gateway.deleteFile("x"),
      ];
      for (const call of calls) await expect(call()).rejects.toThrow();
      expect(fetch).not.toHaveBeenCalled();
    },
  );
});

it("streams download through RPC without exposing upstream headers", async () => {
  const file = {
    id: "file",
    name: "x",
    mimeType: "text/plain",
    parents: ["dir"],
    trashed: false,
    size: "2",
    modifiedTime: "2026-01-01T00:00:00Z",
  };
  let release!: () => void;
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  const fetch = vi.fn(async (input: string) => {
    const url = new URL(String(input));
    if (url.searchParams.get("alt") === "media") {
      return new Response(
        new ReadableStream({
          async start(controller) {
            controller.enqueue(new Uint8Array([1]));
            await wait;
            controller.enqueue(new Uint8Array([2]));
            controller.close();
          },
        }),
        { headers: { "content-length": "2", "x-sentinel": "private" } },
      );
    }
    return Response.json({
      files: url.searchParams.get("q")!.includes("'dummy-root'")
        ? [
            {
              ...file,
              id: "dir",
              name: "app-a",
              parents: ["dummy-root"],
              mimeType: "application/vnd.google-apps.folder",
            },
          ]
        : [file],
    });
  });
  env.GOOGLE_DRIVE = { fetch } as never;
  try {
    const gateway = workerExports.default({ props: { appId: "app-a" } });
    const response = await gateway.downloadFile("x");
    expect(response.bodyUsed).toBe(false);
    expect(response.headers.get("content-type")).toBe("text/plain");
    expect(response.headers.get("content-length")).toBe("2");
    expect(response.headers.get("last-modified")).toBe("Thu, 01 Jan 2026 00:00:00 GMT");
    expect(response.headers.get("x-sentinel")).toBeNull();
    expect(Object.getOwnPropertyNames(Gateway.prototype).sort()).toEqual([
      "constructor",
      "deleteFile",
      "downloadFile",
      "fetch",
      "listFiles",
      "statFile",
      "uploadFile",
    ]);
    release();
    expect(Array.from(new Uint8Array(await response.arrayBuffer()))).toEqual([1, 2]);
  } finally {
    release();
  }
});

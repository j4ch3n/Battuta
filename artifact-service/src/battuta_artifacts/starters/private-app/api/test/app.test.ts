import { describe, expect, it } from "vitest";
import { handle, type Env } from "../src/app";
import type { FileMetadata, GDriveGateway } from "../src/gateways/gdrive";

class MemoryDrive implements GDriveGateway {
  files = new Map<string, { bytes: Uint8Array; contentType: string; modifiedTime: string }>();

  async listFiles(): Promise<FileMetadata[]> {
    return [...this.files].map(([name, f]) => ({
      name,
      contentType: f.contentType,
      size: f.bytes.byteLength,
      modifiedTime: f.modifiedTime,
    }));
  }

  async statFile(name: string): Promise<FileMetadata> {
    const f = this.files.get(name);
    if (!f) throw new Error("Not found");
    return {
      name,
      contentType: f.contentType,
      size: f.bytes.byteLength,
      modifiedTime: f.modifiedTime,
    };
  }

  async downloadFile(name: string): Promise<Response> {
    const f = this.files.get(name);
    if (!f) throw new Error("Not found");
    return new Response(f.bytes, { headers: { "Content-Type": f.contentType } });
  }

  async uploadFile(
    name: string,
    content: ReadableStream<Uint8Array>,
    contentType: string,
  ): Promise<FileMetadata> {
    const bytes = new Uint8Array(await new Response(content).arrayBuffer());
    this.files.set(name, { bytes, contentType, modifiedTime: new Date().toISOString() });
    return this.statFile(name);
  }

  async deleteFile(name: string): Promise<void> {
    this.files.delete(name);
  }
}

const allow = async () => true;
const deny = async () => false;

function env(drive: GDriveGateway): Env {
  return { GDRIVE: drive };
}

function url(path: string): string {
  return `https://example.test/artifacts/a/checklist/api/${path}`;
}

function put(body: unknown): Request {
  return new Request(url("items"), {
    method: "PUT",
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json" },
  });
}

describe("handle", () => {
  it("returns saved items to a fresh session reading the same store", async () => {
    const drive = new MemoryDrive();
    const items = [{ text: "buy milk", done: false }];
    const saved = await handle(put({ items }), env(drive), allow);
    expect(saved.status).toBe(200);

    const read = await handle(new Request(url("items")), env(drive), allow);
    expect(await read.json()).toEqual({ items });
  });

  it("updates items on a second save", async () => {
    const drive = new MemoryDrive();
    await handle(put({ items: [{ text: "a", done: false }] }), env(drive), allow);
    await handle(put({ items: [{ text: "a", done: true }] }), env(drive), allow);

    const read = await handle(new Request(url("items")), env(drive), allow);
    expect(await read.json()).toEqual({ items: [{ text: "a", done: true }] });
  });

  it("returns an empty list when no file exists yet", async () => {
    const read = await handle(new Request(url("items")), env(new MemoryDrive()), allow);
    expect(read.status).toBe(200);
    expect(await read.json()).toEqual({ items: [] });
  });

  it("does not report an empty list when the gateway fails", async () => {
    const drive = new MemoryDrive();
    drive.listFiles = async () => {
      throw new Error("gateway unavailable");
    };
    await expect(handle(new Request(url("items")), env(drive), allow)).rejects.toThrow(
      "gateway unavailable",
    );
  });

  it("rejects unauthorized requests with 401", async () => {
    const response = await handle(new Request(url("items")), env(new MemoryDrive()), deny);
    expect(response.status).toBe(401);
    expect(await response.json()).toEqual({ error: "unauthorized" });
  });

  it.each([
    ["wrong shape", { items: "nope" }],
    ["missing done flag", { items: [{ text: "a" }] }],
    ["empty text", { items: [{ text: "", done: false }] }],
    ["text too long", { items: [{ text: "x".repeat(201), done: false }] }],
    ["too many items", { items: Array.from({ length: 201 }, () => ({ text: "a", done: false })) }],
    [
      "oversized body",
      { items: [{ text: "x".repeat(200), done: false }], pad: "y".repeat(64 * 1024) },
    ],
  ])("rejects an invalid body (%s) with 400", async (_name, body) => {
    const response = await handle(put(body), env(new MemoryDrive()), allow);
    expect(response.status).toBe(400);
  });

  it("rejects malformed JSON with 400", async () => {
    const request = new Request(url("items"), { method: "PUT", body: "{not json" });
    expect((await handle(request, env(new MemoryDrive()), allow)).status).toBe(400);
  });

  it("returns 404 for an unknown path", async () => {
    const response = await handle(new Request(url("unknown")), env(new MemoryDrive()), allow);
    expect(response.status).toBe(404);
  });

  it("returns 404 when the api prefix is missing", async () => {
    const response = await handle(
      new Request("https://example.test/items"),
      env(new MemoryDrive()),
      allow,
    );
    expect(response.status).toBe(404);
  });

  it("returns 405 for an unsupported method", async () => {
    const response = await handle(
      new Request(url("items"), { method: "DELETE" }),
      env(new MemoryDrive()),
      allow,
    );
    expect(response.status).toBe(405);
  });
});

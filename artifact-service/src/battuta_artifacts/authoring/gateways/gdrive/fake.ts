// Local stand-in for the gdrive gateway, used only by local app previews (vite dev auxiliary Workers).
// Same RPC contract as the real gateway; files live in memory and are never written to Drive.
import { WorkerEntrypoint } from "cloudflare:workers";
import type { FileMetadata } from "./types";

type Stored = { bytes: Uint8Array; contentType: string; modifiedTime: string };

const stores = new Map<string, Map<string, Stored>>();

function validateName(name: unknown): asserts name is string {
  if (
    typeof name !== "string" ||
    !name ||
    name === "." ||
    name === ".." ||
    /[/\\\x00-\x1f\x7f]/.test(name)
  ) {
    throw new Error("Invalid name");
  }
}

export default class FakeGDriveGateway extends WorkerEntrypoint<unknown, { appId: string }> {
  fetch(): Response {
    return new Response(null, { status: 404 });
  }

  #files(): Map<string, Stored> {
    const appId = this.ctx.props?.appId;
    if (typeof appId !== "string" || !/^[a-z0-9-]+$/.test(appId)) throw new Error("Invalid app");
    let files = stores.get(appId);
    if (!files) stores.set(appId, (files = new Map()));
    return files;
  }

  #meta(name: string, file: Stored): FileMetadata {
    return {
      name,
      contentType: file.contentType,
      size: file.bytes.byteLength,
      modifiedTime: file.modifiedTime,
    };
  }

  async listFiles(): Promise<FileMetadata[]> {
    return [...this.#files()].map(([name, file]) => this.#meta(name, file));
  }

  async statFile(name: string): Promise<FileMetadata> {
    const files = this.#files();
    validateName(name);
    const file = files.get(name);
    if (!file) throw new Error("Not found");
    return this.#meta(name, file);
  }

  async downloadFile(name: string): Promise<Response> {
    const files = this.#files();
    validateName(name);
    const file = files.get(name);
    if (!file) throw new Error("Not found");
    return new Response(file.bytes, {
      headers: {
        "Content-Type": file.contentType,
        "Last-Modified": new Date(file.modifiedTime).toUTCString(),
      },
    });
  }

  async uploadFile(
    name: string,
    content: ReadableStream<Uint8Array>,
    contentType: string,
  ): Promise<FileMetadata> {
    const files = this.#files();
    validateName(name);
    const bytes = new Uint8Array(await new Response(content).arrayBuffer());
    const file = { bytes, contentType, modifiedTime: new Date().toISOString() };
    files.set(name, file);
    return this.#meta(name, file);
  }

  async deleteFile(name: string): Promise<void> {
    const files = this.#files();
    validateName(name);
    if (!files.delete(name)) throw new Error("Not found");
  }
}

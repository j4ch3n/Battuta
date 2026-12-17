import { WorkerEntrypoint } from "cloudflare:workers";
import { Drive, validateName, validateUpload } from "./drive";
import type { FileMetadata } from "./drive";

export default class GDriveGateway extends WorkerEntrypoint<Env, { appId: string }> {
  // Cloudflare requires an event handler, but Drive access is RPC-only.
  fetch(): Response {
    return new Response(null, { status: 404 });
  }

  #drive(): Drive {
    const appId = this.ctx.props?.appId;
    if (typeof appId !== "string" || !/^[a-z0-9-]+$/.test(appId)) {
      throw new Error("Invalid app");
    }
    return new Drive(this.env.GOOGLE_DRIVE, this.env.ROOT_FOLDER_ID, appId);
  }

  async listFiles(): Promise<FileMetadata[]> {
    return this.#drive().listFiles();
  }

  async statFile(name: string): Promise<FileMetadata> {
    const drive = this.#drive();
    validateName(name);
    return drive.statFile(name);
  }

  async downloadFile(name: string): Promise<Response> {
    const drive = this.#drive();
    validateName(name);
    return drive.downloadFile(name);
  }

  async uploadFile(
    name: string,
    content: ReadableStream<Uint8Array>,
    contentType: string,
  ): Promise<FileMetadata> {
    const drive = this.#drive();
    validateName(name);
    validateUpload(content, contentType);
    return drive.uploadFile(name, content, contentType);
  }

  async deleteFile(name: string): Promise<void> {
    const drive = this.#drive();
    validateName(name);
    return drive.deleteFile(name);
  }
}

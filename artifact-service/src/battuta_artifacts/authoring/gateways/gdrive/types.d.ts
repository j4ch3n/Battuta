// Contract for the Battuta gdrive gateway as seen from a Worker.
// The binding is assigned by battuta-artifact at deploy time; appId is never an argument (it is bound through the service props).

export interface FileMetadata {
  name: string;
  contentType: string;
  size: number;
  modifiedTime: string;
}

export interface GDriveGateway {
  listFiles(): Promise<FileMetadata[]>;
  statFile(name: string): Promise<FileMetadata>;
  downloadFile(name: string): Promise<Response>;
  uploadFile(
    name: string,
    content: ReadableStream<Uint8Array>,
    contentType: string,
  ): Promise<FileMetadata>;
  deleteFile(name: string): Promise<void>;
}

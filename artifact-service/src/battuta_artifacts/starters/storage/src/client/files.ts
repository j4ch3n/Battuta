// The app's file client: the only code an app uses to call the file API on <base>files/<key>. Uses fetch alone.

export type FileEntry = { key: string; size: number; uploaded: string };
export type FileList = { files: FileEntry[]; truncated: boolean; cursor?: string };
export type ListOptions = { prefix?: string; limit?: number; cursor?: string };

// Vite fills in BASE_URL at build time; outside Vite (in plain Node tests) there is no import.meta.env.
function base(): string {
  return import.meta.env?.BASE_URL ?? "/";
}

// Keys keep their slashes; each path segment is encoded on its own.
// An empty key, an empty segment (leading, trailing or doubled slash), or a "." or ".." segment, is rejected: URL parsing would collapse it and address a different file.
function fileUrl(key: string): string {
  const segments = key.split("/");
  if (segments.some((segment) => segment === "" || segment === "." || segment === "..")) {
    throw new Error("invalid file key");
  }
  return base() + "files/" + segments.map(encodeURIComponent).join("/");
}

// The server's { error } text, when the body can be read. The status is read first, so a body that fails to read is no problem.
async function serverError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { error?: unknown };
    return typeof body.error === "string" ? `: ${body.error}` : "";
  } catch {
    return "";
  }
}

async function failed(subject: string, response: Response): Promise<Error> {
  return new Error(
    `${subject} failed with status ${response.status}${await serverError(response)}`,
  );
}

export async function list(options: ListOptions = {}): Promise<FileList> {
  const params = new URLSearchParams();
  if (options.prefix !== undefined) params.set("prefix", options.prefix);
  if (options.limit !== undefined) params.set("limit", String(options.limit));
  if (options.cursor !== undefined) params.set("cursor", options.cursor);
  const query = params.toString();
  const response = await fetch(base() + "files/" + (query ? `?${query}` : ""), {
    credentials: "same-origin",
  });
  if (!response.ok) throw await failed("List of files", response);
  return (await response.json()) as FileList;
}

export async function read(key: string): Promise<Response> {
  const response = await fetch(fileUrl(key));
  if (!response.ok) throw await failed(`Read of ${key}`, response);
  return response;
}

export async function remove(key: string): Promise<void> {
  const response = await fetch(fileUrl(key), { method: "DELETE", credentials: "same-origin" });
  if (!response.ok) throw await failed(`Remove of ${key}`, response);
}

// Streams are not accepted: the server requires Content-Length, which a ReadableStream body does not send.
// Resolves with the server's size notice (files over 25 MB), when it sends one.
export async function upload(
  key: string,
  body: Blob | ArrayBuffer | ArrayBufferView<ArrayBuffer> | string,
  contentType: string,
): Promise<{ notice?: string }> {
  const url = fileUrl(key);
  let response: Response;
  try {
    response = await fetch(url, {
      method: "PUT",
      body,
      headers: { "content-type": contentType },
      credentials: "same-origin",
    });
  } catch (cause) {
    throw new Error(`Upload of ${key} failed: could not confirm it was saved.`, { cause });
  }
  if (response.status === 413) {
    throw new Error(`Upload of ${key} is too large, not saved${await serverError(response)}`);
  }
  if (!response.ok) throw await failed(`Upload of ${key}`, response);
  if (response.status !== 201) {
    throw new Error(`Upload of ${key} failed with status ${response.status}`);
  }
  // The status is authoritative: a 201 is saved even when its JSON reply cannot be read.
  let notice: string | undefined;
  try {
    notice = ((await response.json()) as { notice?: string }).notice;
  } catch {
    notice = undefined;
  }
  return { notice };
}

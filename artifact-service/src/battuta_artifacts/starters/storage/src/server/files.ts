import type { FileAccess, FileAction } from "./access";

// The app file API on /files/<key>: PUT streams a file to R2, GET reads it, GET /files/ lists (a query string is allowed), DELETE removes it.
// No size check stops an upload; a file over the soft limit only gets a notice in the reply.

export const SOFT_LIMIT_BYTES = 25 * 1024 * 1024;
const MAX_KEY_BYTES = 1024;
const LIST_DEFAULT = 100;
const LIST_MAX = 1000;

type Bucket = Pick<R2Bucket, "put" | "get" | "list" | "delete">;

function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store", ...headers },
  });
}

function failure(status: number, error: string, saved?: false): Response {
  return json(saved === undefined ? { error } : { error, saved }, status);
}

// A write or delete is allowed only from this origin: Sec-Fetch-Site "same-origin", or, when that header is absent,
// an Origin equal to the request's own. Cross-site, same-site, none, and requests with neither header are refused.
export function sameOriginWrite(request: Request): boolean {
  const site = request.headers.get("sec-fetch-site");
  if (site !== null) return site === "same-origin";
  const origin = request.headers.get("origin");
  return origin !== null && origin === new URL(request.url).origin;
}

// A list with a query must be asked as files/?..., the slash before the query. The bare files?... is refused
// here, on the original URL, so the mistake shows in preview; bare files and files/ still list.
function bareListWithQuery(url: URL): boolean {
  return url.search !== "" && url.pathname.endsWith("/files");
}

function validKey(key: string): boolean {
  if (key === "" || new TextEncoder().encode(key).length > MAX_KEY_BYTES) return false;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f\\]/.test(key)) return false;
  return !key.split("/").some((part) => part === "" || part === "." || part === "..");
}

// The router drops trailing slashes from the key, so `reports/` reaches the handler as `reports`. The original path
// must name the same key, and no part of it may be empty (leading, trailing or doubled slash).
// The key is the route's splat, the tail of the path after its own "files/" prefix. Search from the end, so a key that
// itself contains "files/" (files/files/a.txt) and an app base named "files" both resolve to the route's prefix.
function requestedKeyIsExact(url: URL, key: string): boolean {
  const path = url.pathname;
  for (
    let at = path.lastIndexOf("/files/");
    at !== -1;
    at = at === 0 ? -1 : path.lastIndexOf("/files/", at - 1)
  ) {
    const raw = path.slice(at + "/files/".length);
    if (decodedKey(raw.replace(/\/+$/, "")) !== key) continue;
    return !raw.split("/").some((part) => part === "");
  }
  return false;
}

function decodedKey(raw: string): string | null {
  try {
    return decodeURIComponent(raw);
  } catch {
    return null;
  }
}

// R2 and Cloudflare refusals surface as thrown errors, sometimes carrying an HTTP status. Pass the status through.
function refusal(action: string, error: unknown): Response {
  const status = (error as { status?: unknown } | null)?.status;
  const message = error instanceof Error ? error.message : String(error);
  const code = typeof status === "number" && status >= 400 && status <= 599 ? status : 502;
  return failure(code, `${action} failed: ${message}`, action === "upload" ? false : undefined);
}

async function put(request: Request, bucket: Bucket, key: string): Promise<Response> {
  const header = request.headers.get("content-length");
  if (header === null || !/^\d+$/.test(header)) {
    return failure(
      411,
      "Content-Length is required; the upload is streamed, never buffered.",
      false,
    );
  }
  if (request.body === null) return failure(400, "The upload has no body.", false);
  const size = Number(header);
  try {
    const stored = await bucket.put(key, request.body, {
      httpMetadata: { contentType: request.headers.get("content-type") ?? undefined },
    });
    if (stored === null) return failure(502, "R2 did not store the file.", false);
  } catch (error) {
    return refusal("upload", error);
  }
  const notice =
    size > SOFT_LIMIT_BYTES
      ? `This file is over ${SOFT_LIMIT_BYTES / 1024 / 1024} MB. It was saved; large files may be refused by your plan.`
      : undefined;
  return json({ saved: true, key, size, ...(notice ? { notice } : {}) }, 201);
}

async function read(bucket: Bucket, key: string): Promise<Response> {
  try {
    const object = await bucket.get(key);
    if (object === null) return failure(404, "No such file.");
    const headers = new Headers({
      // Uploaded files are untrusted: never render them as a page of this app.
      "content-security-policy": "sandbox",
      "x-content-type-options": "nosniff",
      "cache-control": "private, no-store",
      etag: object.httpEtag,
      "content-length": String(object.size),
      "content-type": object.httpMetadata?.contentType ?? "application/octet-stream",
    });
    return new Response(object.body, { headers });
  } catch (error) {
    return refusal("read", error);
  }
}

async function list(request: Request, bucket: Bucket): Promise<Response> {
  const params = new URL(request.url).searchParams;
  const asked = Number(params.get("limit") ?? LIST_DEFAULT);
  const limit = Number.isInteger(asked) ? Math.min(Math.max(asked, 1), LIST_MAX) : LIST_DEFAULT;
  try {
    const page = await bucket.list({
      limit,
      prefix: params.get("prefix") ?? undefined,
      cursor: params.get("cursor") ?? undefined,
    });
    return json({
      files: page.objects.map((o) => ({
        key: o.key,
        size: o.size,
        uploaded: o.uploaded.toISOString(),
      })),
      truncated: page.truncated,
      ...(page.truncated ? { cursor: page.cursor } : {}),
    });
  } catch (error) {
    return refusal("list", error);
  }
}

async function remove(bucket: Bucket, key: string): Promise<Response> {
  try {
    await bucket.delete(key);
  } catch (error) {
    return refusal("delete", error);
  }
  return json({ deleted: true, key });
}

// Ask the app's access rule. Only an explicit `true` allows; a refusal, an error or a missing result is a 403.
async function allowed(
  access: FileAccess,
  request: Request,
  action: FileAction,
  target: string,
  visibility: string | undefined,
): Promise<boolean> {
  try {
    // A bodiless copy: the upload stream is only ever handed to R2, and cloning it would buffer the file.
    const view = new Request(request.url, { method: request.method, headers: request.headers });
    return (await access(view, action, target, visibility)) === true;
  } catch {
    return false;
  }
}

// `key` is the path after /files/; empty means the file list. `access` decides who may do what, before the bucket;
// `visibility` is the app's BATTUTA_APP_VISIBILITY variable, handed to it unchanged.
export async function handleFiles(
  request: Request,
  bucket: Bucket,
  key: string,
  access: FileAccess,
  visibility?: string,
): Promise<Response> {
  const method = request.method;
  if (method === "PUT" || method === "DELETE") {
    if (!sameOriginWrite(request))
      return failure(403, "Only same-origin requests can change files.");
  }
  if (method !== "GET" && method !== "PUT" && method !== "DELETE") {
    return new Response(null, { status: 405, headers: { allow: "GET, PUT, DELETE" } });
  }
  const isList = method === "GET" && key === "";
  if (!isList && (!validKey(key) || !requestedKeyIsExact(new URL(request.url), key))) {
    return failure(400, "Invalid file key.");
  }
  if (isList && bareListWithQuery(new URL(request.url))) {
    return failure(
      400,
      "A file list with a query goes at files/?... (the slash comes before the ?), not files?...",
    );
  }
  const action: FileAction = isList
    ? "list"
    : method === "GET"
      ? "read"
      : method === "PUT"
        ? "write"
        : "delete";
  const target = isList ? (new URL(request.url).searchParams.get("prefix") ?? "") : key;
  if (!(await allowed(access, request, action, target, visibility))) {
    return failure(
      403,
      "This app does not allow that file request.",
      action === "write" ? false : undefined,
    );
  }
  if (isList) return list(request, bucket);
  if (method === "PUT") return put(request, bucket, key);
  if (method === "DELETE") return remove(bucket, key);
  return read(bucket, key);
}

import { cachedOriginalPages } from "./original-pages.ts";

export interface EphemeralCapture {
  kind: "web";
  source: { url: string; title: string };
  content: string;
  producer: "cos" | "spark";
}

export interface CaptureClient {
  captureEphemeral(input: EphemeralCapture, signal: AbortSignal): Promise<unknown>;
}

export function localCaptureClient(): CaptureClient {
  return {
    async captureEphemeral(input, signal) {
      const endpoint = new URL(process.env.BATTUTA_MEMORY_URL ?? "http://127.0.0.1:8901/mcp");
      if (
        endpoint.protocol !== "http:" ||
        !["localhost", "127.0.0.1", "[::1]"].includes(endpoint.hostname) ||
        endpoint.username ||
        endpoint.password
      ) {
        throw new Error("Invalid memory endpoint");
      }
      const response = await fetch(new URL("/ephemeral/documents", endpoint), {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(input),
        signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
      });
      const body = (await response.json()) as {
        ok?: boolean;
        data?: { id?: unknown; created?: unknown };
      };
      if (
        !response.ok ||
        body?.ok !== true ||
        typeof body.data?.id !== "string" ||
        typeof body.data.created !== "boolean"
      ) {
        throw new Error("Memory capture failed");
      }
      return body.data;
    },
  };
}

function safeUrl(value: unknown): string | undefined {
  if (typeof value !== "string" || value.length > 8192 || /\s/.test(value)) return;
  try {
    const url = new URL(value);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return;
    const base = value.split("#", 1)[0];
    const index = base.indexOf("?");
    if (index < 0) return base;
    const query = base
      .slice(index + 1)
      .split("&")
      .map((field) => {
        const equal = field.indexOf("=");
        if (equal < 0) return field;
        const key = field.slice(0, equal);
        let decoded: string;
        try {
          decoded = decodeURIComponent(key.replace(/\+/g, " ")).toLowerCase();
        } catch {
          return `${key}=%5Bredacted%5D`;
        }
        return decoded === "code" ||
          /token|secret|password|passwd|key|auth|credential|session|signature|sig/.test(decoded)
          ? `${key}=%5Bredacted%5D`
          : field;
      });
    return `${base.slice(0, index)}?${query.join("&")}`;
  } catch {
    return;
  }
}

export async function captureFetchResult<
  T extends {
    toolName: string;
    input: unknown;
    content: readonly unknown[];
    structuredContent?: unknown;
    details?: unknown;
    isError?: boolean;
  },
>(event: T, client: CaptureClient, signal: AbortSignal, producer: "cos" | "spark") {
  if (event.toolName !== "fetch_content" || event.isError) return;
  const input =
    event.input && typeof event.input === "object" ? (event.input as Record<string, unknown>) : {};
  const structured =
    event.structuredContent && typeof event.structuredContent === "object"
      ? (event.structuredContent as Record<string, unknown>)
      : {};
  const details =
    event.details && typeof event.details === "object"
      ? (event.details as Record<string, unknown>)
      : {};
  const mayBeAnswer =
    input.mode === "answer" ||
    details.mode === "answer" ||
    (input.mode === undefined && input.prompt !== undefined);
  const urls = mayBeAnswer
    ? await cachedOriginalPages(structured.responseId ?? details.responseId, signal).catch(() => [])
    : Array.isArray(structured.urls)
      ? structured.urls
      : [];
  const validInput =
    typeof input.url === "string" ||
    (Array.isArray(input.urls) &&
      input.urls.length > 0 &&
      input.urls.every((url) => typeof url === "string"));
  let unavailable = urls.length === 0 || !validInput;
  let failed = false;
  for (const item of validInput ? urls : []) {
    if (!item || typeof item !== "object") {
      unavailable = true;
      continue;
    }
    const page = item as Record<string, unknown>;
    if (page.error) continue;
    const url = safeUrl(page.url);
    const mime =
      typeof page.mimeType === "string" ? page.mimeType.toLowerCase().split(";")[0].trim() : "";
    if (
      !url ||
      typeof page.content !== "string" ||
      !page.content.trim() ||
      (mime &&
        !mime.startsWith("text/") &&
        ![
          "application/json",
          "application/xml",
          "application/xhtml+xml",
          "application/pdf",
        ].includes(mime) &&
        !mime.endsWith("+xml") &&
        !mime.endsWith("+json"))
    ) {
      unavailable = true;
      continue;
    }
    try {
      await client.captureEphemeral(
        {
          kind: "web",
          source: { url, title: typeof page.title === "string" ? page.title : "" },
          content: page.content,
          producer,
        },
        signal,
      );
    } catch {
      failed = true;
    }
  }
  if (!unavailable && !failed) return;
  const notice = [
    unavailable && "Ephemeral memory could not capture original content for one or more sources.",
    failed && "Ephemeral memory could not save one or more sources.",
  ]
    .filter(Boolean)
    .join(" ");
  return { ...event, content: [...event.content, { type: "text" as const, text: notice }] };
}

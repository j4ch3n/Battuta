import { existsSync } from "node:fs";
import { join } from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";

export const DOC_URL = "http://127.0.0.1:8903/mcp";
const CALL_TIMEOUT_MS = 180_000;
const MAX_SLICES = 200;
const FOOTER = "\n\n---\nShowing ";

export class SourceError extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

/** Text blocks of one MCP tool result. */
export type ToolCaller = (
  name: string,
  args: Record<string, unknown>,
  signal: AbortSignal,
) => Promise<{ texts: string[]; isError: boolean }>;

export interface KeptSource {
  doc_id: string;
  output_dir: string;
  origin: string;
  chars: number;
}

/** Split pi-web-access's paging footer off a slice: the body, and where the next slice starts. */
function splitFooter(text: string): {
  body: string;
  footer?: string;
  next?: { responseId: string; offset: number };
} {
  const at = text.lastIndexOf(FOOTER);
  if (at === -1) return { body: text };
  const footer = text.slice(at);
  const id = /responseId: "([^"]+)"/.exec(footer)?.[1];
  const offset = /offset: (\d+)/.exec(footer)?.[1];
  const more = footer.includes("for the next slice") && id && offset;
  return {
    body: text.slice(0, at),
    footer,
    next: more ? { responseId: id, offset: Number(offset) } : undefined,
  };
}

/** Read the whole readable page through pi-web-access: one fetch, then its stored slices in order. */
async function fetchAll(url: string, web: ToolCaller, signal: AbortSignal): Promise<string> {
  const first = await web("fetch_content", { url }, signal);
  if (first.isError || !first.texts[0])
    throw new SourceError("fetch_failed", (first.texts[0] ?? "no content returned").slice(0, 300));
  const head = splitFooter(first.texts[0]);
  const body = head.body;
  let next = head.next;
  const parts = [body];
  let total = body.length;
  for (let slices = 0; next; slices++) {
    if (slices >= MAX_SLICES)
      throw new SourceError("fetch_incomplete", "the page has too many slices");
    const reply = await web(
      "get_search_content",
      { responseId: next.responseId, urlIndex: 0, offset: next.offset },
      signal,
    );
    const text = reply.texts[0] ?? "";
    if (reply.isError) throw new SourceError("fetch_incomplete", text.slice(0, 300));
    const page = splitFooter(text.startsWith("# ") ? text.slice(text.indexOf("\n\n") + 2) : text);
    const range = /chars (\d+)-(\d+) of (\d+)/.exec(page.footer ?? "");
    if (
      !range ||
      Number(range[1]) !== total ||
      Number(range[2]) - Number(range[1]) !== page.body.length
    )
      throw new SourceError("fetch_incomplete", "a stored slice did not continue the page");
    parts.push(page.body);
    total += page.body.length;
    next = page.next;
    if (!next && total !== Number(range[3]))
      throw new SourceError("fetch_incomplete", "the stored page ended early");
  }
  return parts.join("");
}

/** Fetch a web page and store its readable Markdown in the document service; returns its doc_id. */
export async function keepSource(
  input: { url: string; title?: string },
  deps: { web: ToolCaller; doc: ToolCaller },
  signal: AbortSignal,
): Promise<KeptSource> {
  if (!/^https?:\/\/\S+$/.test(input.url))
    throw new SourceError("invalid_url", "url must be an http(s) address");
  const markdown = await fetchAll(input.url, deps.web, signal);
  const args = { markdown, origin: input.url, ...(input.title ? { title: input.title } : {}) };
  const reply = await deps.doc("doc_import", args, signal);
  let data: { doc_id?: string; output_dir?: string; code?: string; message?: string };
  try {
    data = JSON.parse(reply.texts[0] ?? "") as typeof data;
  } catch {
    throw new SourceError("doc_failed", "the document service returned an unexpected response");
  }
  if (reply.isError || !data.doc_id || !data.output_dir)
    throw new SourceError(
      data.code ?? "doc_failed",
      data.message ?? "the document service did not store the page",
    );
  return {
    doc_id: data.doc_id,
    output_dir: data.output_dir,
    origin: input.url,
    chars: markdown.length,
  };
}

/** One MCP client session; call `close` when done so a stdio server process exits. */
export async function connectCaller(
  transport: StdioClientTransport | StreamableHTTPClientTransport,
  signal: AbortSignal,
): Promise<{ call: ToolCaller; close: () => Promise<void> }> {
  const client = new Client({ name: "battuta-sources", version: "0.1.0" });
  await client.connect(transport, { signal });
  return {
    async call(name, args, callSignal) {
      const result = await client.callTool({ name, arguments: args }, undefined, {
        signal: callSignal,
        timeout: CALL_TIMEOUT_MS,
      });
      const content = (result.content ?? []) as { type?: string; text?: string }[];
      return {
        texts: content.flatMap((part) =>
          part.type === "text" && typeof part.text === "string" ? [part.text] : [],
        ),
        isError: result.isError === true,
      };
    },
    close: () => client.close(),
  };
}

/**
 * pi-web-access's own MCP server from the profile's project-scope packages (the bot runs in its
 * profile directory). It inherits PI_CODING_AGENT_DIR, so it reads CoS's private web settings.
 */
export function webTransport(profileDir = process.cwd()): StdioClientTransport {
  if (!process.env.PI_CODING_AGENT_DIR)
    throw new SourceError("not_configured", "PI_CODING_AGENT_DIR is not set");
  const script = join(
    profileDir,
    ".pi",
    "npm",
    "node_modules",
    "pi-web-access",
    "dist",
    "mcp-cli.js",
  );
  if (!existsSync(script))
    throw new SourceError("not_configured", "pi-web-access is not installed for this bot");
  return new StdioClientTransport({
    command: process.execPath,
    args: [script],
    env: Object.fromEntries(
      Object.entries(process.env).filter(
        (entry): entry is [string, string] => entry[1] !== undefined,
      ),
    ),
    stderr: "ignore",
  });
}

export const docTransport = () => new StreamableHTTPClientTransport(new URL(DOC_URL));

import type { GDriveGateway } from "./gateways/gdrive";

export interface Env {
  GDRIVE: GDriveGateway;
  ACCESS_TEAM_DOMAIN?: string;
  ACCESS_AUD?: string;
  ACCESS_MODE?: string;
}

type Item = { text: string; done: boolean };

const MAX_ITEMS = 200;
const MAX_BYTES = 64 * 1024;
const ITEMS_FILE = "items.json";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function isItem(value: unknown): value is Item {
  if (typeof value !== "object" || value === null) return false;
  const { text, done } = value as Record<string, unknown>;
  return (
    typeof text === "string" && text.length >= 1 && text.length <= 200 && typeof done === "boolean"
  );
}

async function parseItems(request: Request): Promise<{ items: Item[] } | null> {
  const raw = await request.text();
  if (new TextEncoder().encode(raw).byteLength > MAX_BYTES) return null;
  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch {
    return null;
  }
  const items = (body as { items?: unknown })?.items;
  if (!Array.isArray(items) || items.length > MAX_ITEMS || !items.every(isItem)) return null;
  return { items };
}

export async function handle(
  request: Request,
  env: Env,
  verify: (req: Request, env: Env) => Promise<boolean>,
): Promise<Response> {
  const path = new URL(request.url).pathname;
  const marker = "/api/";
  const index = path.indexOf(marker);
  if (index === -1) return json({ error: "not_found" }, 404);
  const rest = path.slice(index + marker.length);

  if (!(await verify(request, env))) return json({ error: "unauthorized" }, 401);

  if (rest !== "items") return json({ error: "not_found" }, 404);

  if (request.method === "GET") {
    // Only a missing file means "nothing saved yet"; any other gateway failure must not look like an empty list.
    const files = await env.GDRIVE.listFiles();
    if (!files.some((file) => file.name === ITEMS_FILE)) return json({ items: [] });
    const response = await env.GDRIVE.downloadFile(ITEMS_FILE);
    return new Response(response.body, { headers: { "Content-Type": "application/json" } });
  }

  if (request.method === "PUT") {
    const parsed = await parseItems(request);
    if (!parsed) return json({ error: "invalid_body" }, 400);
    const serialized = JSON.stringify(parsed);
    const content = new Blob([serialized]).stream();
    await env.GDRIVE.uploadFile(ITEMS_FILE, content, "application/json");
    return new Response(serialized, {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }

  return json({ error: "method_not_allowed" }, 405);
}

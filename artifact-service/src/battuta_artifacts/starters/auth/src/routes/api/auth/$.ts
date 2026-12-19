import { createFileRoute } from "@tanstack/react-router";
import { env } from "cloudflare:workers";
import type { AuthGateway } from "../../../gateways/auth";

// Better Auth's routes (sign-in, callback, sign-out, session) run inside the auth gateway for this app.
// The request is forwarded unchanged; the gateway sets cookies for this host only.
async function forward({ request }: { request: Request }): Promise<Response> {
  const upstream = await (env as unknown as { AUTH: AuthGateway }).AUTH.fetch(request);
  const headers = new Headers(upstream.headers);
  headers.delete("set-cookie");
  for (const cookie of upstream.headers.getSetCookie()) headers.append("set-cookie", cookie);
  headers.set("cache-control", "no-store");
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers,
  });
}

export const Route = createFileRoute("/api/auth/$")({
  server: { handlers: { GET: forward, POST: forward } },
});

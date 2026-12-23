// Local stand-in for the auth gateway, used only by local app previews (vite dev auxiliary Workers).
// Same RPC contract as the real gateway; it never touches a database and always signs in one fixed user.
import { WorkerEntrypoint } from "cloudflare:workers";
import type { AuthSession, AuthUserSummary } from "./types";

const user = {
  id: "preview-user",
  name: "Preview User",
  email: "preview@example.com",
  image: null,
};

// Named like the production entrypoint: gateways.json sets export_name, and the binding must match it.
export class AuthGateway extends WorkerEntrypoint<unknown, { appId: string }> {
  fetch(request: Request): Response {
    // Sign-in answers with the same JSON shape as Better Auth; the app's SignIn component follows `url`.
    if (new URL(request.url).pathname === "/api/auth/sign-in/social" && request.method === "POST") {
      return Response.json({ url: "/", redirect: true });
    }
    return new Response(null, { status: 404 });
  }

  async getSession(): Promise<AuthSession> {
    return {
      user,
      session: {
        id: "preview-session",
        expiresAt: new Date(Date.now() + 86_400_000).toISOString(),
      },
    };
  }

  async getUsersByIds(ids: string[]): Promise<AuthUserSummary[]> {
    return [...new Set(ids)]
      .filter((id) => id === user.id)
      .map((id) => ({ id, name: user.name, image: null, enabled: true }));
  }
}

export default AuthGateway;

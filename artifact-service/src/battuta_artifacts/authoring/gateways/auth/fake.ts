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
  async fetch(request: Request): Promise<Response> {
    const { pathname } = new URL(request.url);
    if (request.method !== "POST") {
      return new Response(null, { status: 404 });
    }
    // Sign-in answers with the same JSON shape as Better Auth; the app's SignIn component follows `url`.
    if (pathname === "/api/auth/sign-in/social" || pathname === "/api/auth/sign-in/email-otp") {
      return Response.json({ url: "/", redirect: true });
    }
    // Email-code send answers neutrally and never sends mail, so it cannot reveal whether an account exists.
    if (pathname === "/api/auth/email-otp/send-verification-otp") {
      const body = (await request.json().catch(() => null)) as { type?: unknown } | null;
      if (body?.type === "sign-in") {
        return Response.json({ success: true });
      }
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

import { env } from "cloudflare:workers";
import { createServerFn } from "@tanstack/react-start";
import { getRequestHeaders } from "@tanstack/react-start/server";
import type { AuthGateway, AuthSession } from "../gateways/auth";

// The signed-in active user for this request, or null. Server code only; the gateway checks the cookie.
export const currentUser = createServerFn({ method: "GET" }).handler(
  async (): Promise<AuthSession | null> => {
    const headers = getRequestHeaders();
    const { AUTH } = env as unknown as { AUTH: AuthGateway };
    return AUTH.getSession({
      cookie: headers.get("cookie"),
      authorization: headers.get("authorization"),
    });
  },
);

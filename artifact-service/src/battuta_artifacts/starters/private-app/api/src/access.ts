import { createRemoteJWKSet, jwtVerify, type JWTVerifyGetKey } from "jose";
import type { Env } from "./app";

const jwksByTeam = new Map<string, JWTVerifyGetKey>();

function jwksFor(teamDomain: string): JWTVerifyGetKey {
  let jwks = jwksByTeam.get(teamDomain);
  if (!jwks) {
    jwks = createRemoteJWKSet(new URL(`https://${teamDomain}/cdn-cgi/access/certs`));
    jwksByTeam.set(teamDomain, jwks);
  }
  return jwks;
}

// Fails closed: anything unverifiable is rejected. ACCESS_MODE=preview is only set for local wrangler dev previews.
export async function verifyAccess(request: Request, env: Env): Promise<boolean> {
  if (env.ACCESS_MODE === "preview") return true;
  const teamDomain = env.ACCESS_TEAM_DOMAIN;
  const aud = env.ACCESS_AUD;
  const token = request.headers.get("Cf-Access-Jwt-Assertion");
  if (!teamDomain || !aud || !token) return false;
  try {
    await jwtVerify(token, jwksFor(teamDomain), { issuer: `https://${teamDomain}`, audience: aud });
    return true;
  } catch {
    return false;
  }
}

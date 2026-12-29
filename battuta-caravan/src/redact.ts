import { decodeUrlPart } from "./proxy.ts";

export const REDACTED = "[redacted]";

export type Redact = (text: string) => string;

/**
 * Builds a redactor for the credentials in the given URLs. Every log line and error message the
 * base host writes passes through it, so a credential in the proxy URL never leaves the process.
 */
export function createRedactor(urls: readonly URL[]): Redact {
  const secrets = new Set<string>();
  for (const url of urls) {
    if (url.username === "" && url.password === "") {
      continue;
    }
    const parts = [url.username, url.password].filter((part) => part !== "");
    const userinfo = url.password === "" ? url.username : `${url.username}:${url.password}`;
    for (const value of [
      ...parts,
      userinfo,
      ...parts.map(decodeUrlPart),
      decodeUrlPart(userinfo),
    ]) {
      if (value !== "") {
        secrets.add(value);
      }
    }
  }
  // Longest first, so a whole userinfo is removed before its parts.
  const ordered = [...secrets].sort((a, b) => b.length - a.length);
  return (text) => ordered.reduce((out, secret) => out.split(secret).join(REDACTED), text);
}

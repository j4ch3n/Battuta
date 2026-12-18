import { describe, expect, it } from "vitest";
import { verifyAccess } from "../src/access";
import type { Env } from "../src/app";

const drive = {} as Env["GDRIVE"];
const request = (token?: string) =>
  new Request("https://example.test/artifacts/a/checklist/api/items", {
    headers: token ? { "Cf-Access-Jwt-Assertion": token } : {},
  });

describe("verifyAccess", () => {
  it("allows requests in preview mode", async () => {
    expect(await verifyAccess(request(), { GDRIVE: drive, ACCESS_MODE: "preview" })).toBe(true);
  });

  it.each([
    ["missing team domain", { ACCESS_AUD: "aud" }, "token"],
    ["missing AUD", { ACCESS_TEAM_DOMAIN: "team.example.test" }, "token"],
    [
      "missing assertion header",
      { ACCESS_TEAM_DOMAIN: "team.example.test", ACCESS_AUD: "aud" },
      undefined,
    ],
  ])("fails closed on %s", async (_name, settings, token) => {
    expect(await verifyAccess(request(token), { GDRIVE: drive, ...settings })).toBe(false);
  });
});

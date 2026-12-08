import { afterEach, expect, it, vi } from "vitest";
import {
  clearPendingAnnealing,
  listCuriositySeeds,
  maintainCuriositySeeds,
  recordProbe,
  updateCuriositySeed,
  upsertOwnerMention,
} from "../seeds.ts";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it("uses the trusted service credential and returns seed data", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  const seed = { id: "seed", topic: "topic" };
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify([seed])));
  vi.stubGlobal("fetch", fetcher);
  expect(await listCuriositySeeds()).toEqual([seed]);
  const [url, options] = fetcher.mock.calls[0];
  expect(url).toContain("/rest/v1/curiosity_seeds?");
  expect(options.headers.apikey).toBe("test-secret");
  expect(url).toContain("limit=50");
});

it("sends lifecycle requests to their RPCs", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  const fetcher = vi
    .fn()
    .mockResolvedValueOnce(new Response(JSON.stringify({ id: "seed" })))
    .mockResolvedValueOnce(new Response("false"))
    .mockResolvedValueOnce(new Response("null"))
    .mockResolvedValueOnce(new Response("null"))
    .mockResolvedValueOnce(new Response("[]"));
  vi.stubGlobal("fetch", fetcher);
  expect(await upsertOwnerMention({ topic: "t", notes: "n", matchedId: "seed" })).toEqual({
    id: "seed",
  });
  expect(
    await recordProbe({ id: "seed", angle: "a", result: "discarded", expectedLastProbedAt: null }),
  ).toBe(false);
  await updateCuriositySeed("seed", "engaged");
  await clearPendingAnnealing();
  expect(await maintainCuriositySeeds()).toEqual([]);
  expect(fetcher.mock.calls.map(([url]) => new URL(url).pathname)).toEqual([
    "/rest/v1/rpc/upsert_owner_mention",
    "/rest/v1/rpc/record_curiosity_probe",
    "/rest/v1/rpc/update_curiosity_seed",
    "/rest/v1/rpc/clear_pending_annealing",
    "/rest/v1/rpc/maintain_curiosity_seeds",
  ]);
  expect(fetcher.mock.calls[0][1].headers.accept).toBe("application/vnd.pgrst.object+json");
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({
    p_id: "seed",
    p_angle: "a",
    p_result: "discarded",
    p_expected_last_probed_at: null,
  });
});

it("does not leak response bodies or credentials in errors", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("test-secret", { status: 500 })));
  await expect(listCuriositySeeds()).rejects.toThrow("Curiosity seed request failed");
  try {
    await listCuriositySeeds();
  } catch (error) {
    expect(String(error)).not.toContain("test-secret");
  }
});

it("sanitizes network and malformed response errors", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockRejectedValueOnce(new Error("test-secret"))
      .mockResolvedValueOnce(new Response("test-secret")),
  );
  for (let i = 0; i < 2; i++) {
    await expect(listCuriositySeeds()).rejects.toThrow(/^Curiosity seed request failed$/);
  }
});

it("rejects missing credentials without making a request", async () => {
  vi.stubEnv("SUPABASE_URL", "");
  vi.stubEnv("SUPABASE_SECRET_KEY", "");
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  await expect(listCuriositySeeds()).rejects.toThrow("Supabase credentials are required");
  expect(fetcher).not.toHaveBeenCalled();
});

it("accepts empty successful responses from void RPCs", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
  await expect(clearPendingAnnealing()).resolves.toBeUndefined();
});

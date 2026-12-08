import { afterEach, expect, it, vi } from "vitest";
import {
  clearPendingAnnealing,
  maintainCuriositySeeds,
  recordProbe,
  updateCuriositySeed,
  upsertOwnerMention,
} from "../seeds.ts";

type FetchMock = ReturnType<typeof vi.fn<(url: string, init?: RequestInit) => Promise<Response>>>;
const jsonResponse = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body)));
const headersOf = (init: RequestInit | undefined) => init?.headers as Record<string, string>;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it("uses the trusted service credential and returns seed data", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  const seed = { id: "seed", topic: "topic", revision: 3 };
  const fetcher: FetchMock = vi.fn(() => jsonResponse([seed]));
  vi.stubGlobal("fetch", fetcher);
  expect(await maintainCuriositySeeds()).toEqual([seed]);
  const [url, init] = fetcher.mock.calls[0];
  expect(url).toBe("https://example.test/rest/v1/rpc/maintain_curiosity_seeds");
  expect(headersOf(init).apikey).toBe("test-secret");
});

it("sends lifecycle requests to their RPCs", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  const fetcher: FetchMock = vi
    .fn<(url: string, init?: RequestInit) => Promise<Response>>()
    .mockReturnValueOnce(jsonResponse({ id: "seed" }))
    .mockReturnValueOnce(Promise.resolve(new Response("false")))
    .mockReturnValueOnce(Promise.resolve(new Response("null")))
    .mockReturnValueOnce(Promise.resolve(new Response("null")))
    .mockReturnValueOnce(jsonResponse([]));
  vi.stubGlobal("fetch", fetcher);
  expect(await upsertOwnerMention({ topic: "t", notes: "n" })).toEqual({ id: "seed" });
  expect(
    await recordProbe({ id: "seed", angle: "a", result: "discarded", expectedRevision: 3 }),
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
  const [upsertInit] = fetcher.mock.calls[0].slice(1) as [RequestInit];
  expect(JSON.parse(upsertInit.body as string)).toEqual({ p_topic: "t", p_notes: "n" });
  expect(headersOf(upsertInit).accept).toBe("application/vnd.pgrst.object+json");
  const [, probeInit] = fetcher.mock.calls[1];
  expect(JSON.parse(probeInit?.body as string)).toEqual({
    p_id: "seed",
    p_angle: "a",
    p_result: "discarded",
    p_expected_revision: 3,
  });
});

it("does not leak response bodies or credentials in errors", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response("test-secret", { status: 500 }))),
  );
  await expect(maintainCuriositySeeds()).rejects.toThrow("Curiosity seed request failed");
  const error = await maintainCuriositySeeds().catch((reason: unknown) => reason);
  expect(String(error)).not.toContain("test-secret");
});

it("sanitizes network and malformed response errors", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  vi.stubGlobal(
    "fetch",
    vi
      .fn<(url: string, init?: RequestInit) => Promise<Response>>()
      .mockRejectedValueOnce(new Error("test-secret"))
      .mockReturnValueOnce(Promise.resolve(new Response("test-secret"))),
  );
  for (let i = 0; i < 2; i++) {
    await expect(maintainCuriositySeeds()).rejects.toThrow(/^Curiosity seed request failed$/);
  }
});

it("rejects missing credentials without making a request", async () => {
  vi.stubEnv("SUPABASE_URL", "");
  vi.stubEnv("SUPABASE_SECRET_KEY", "");
  const fetcher = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
  vi.stubGlobal("fetch", fetcher);
  await expect(maintainCuriositySeeds()).rejects.toThrow("Supabase credentials are required");
  expect(fetcher).not.toHaveBeenCalled();
});

it("accepts empty successful responses from void RPCs", async () => {
  vi.stubEnv("SUPABASE_URL", "https://example.test");
  vi.stubEnv("SUPABASE_SECRET_KEY", "test-secret");
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response(null, { status: 204 }))),
  );
  await expect(clearPendingAnnealing()).resolves.toBeUndefined();
});

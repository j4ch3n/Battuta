import { expect, it, vi } from "vitest";
import type { CuriositySeed } from "../seeds.ts";
import { pickSeed, seedTriageTools } from "../triage.ts";

const now = new Date("2026-12-08T00:00:00Z");
const seed = (id: string, changes: Partial<CuriositySeed> = {}): CuriositySeed => ({
  id,
  topic: id,
  notes: "old source from 1990",
  interest_level: 1,
  ignore_count: 0,
  probe_result_discarded_count: 0,
  explored_angles: [],
  pending_annealing: false,
  status: "active",
  last_mentioned_at: now.toISOString(),
  last_probed_at: null,
  last_delivered_at: null,
  revision: 1,
  ...changes,
});

it("filters eligibility, including cooldown boundary and the first 50 input seeds", () => {
  expect(pickSeed([], now, () => 0)).toBeNull();
  const excluded = [
    seed("retired", { status: "retired" }),
    seed("pending", { pending_annealing: true }),
    seed("recent", { last_probed_at: "2026-12-01T00:00:01Z" }),
  ];
  expect(pickSeed(excluded, now, () => 0)).toBeNull();
  const eligible = seed("old source", { last_probed_at: "2026-12-01T00:00:00Z" });
  expect(pickSeed([...excluded, eligible], now, () => 0)).toBe(eligible);
  expect(
    pickSeed([...Array.from({ length: 50 }, () => excluded[0]), eligible], now, () => 0),
  ).toBeNull();
});

it("draws in input order with age decay, temperature and stable softmax", () => {
  const a = seed("a", { interest_level: 1000, last_mentioned_at: "2026-12-07T00:00:00Z" });
  const b = seed("b", { interest_level: 950 });
  const scoreA = 1000 * Math.exp(-0.05);
  const threshold = 1 / (1 + Math.exp((950 - scoreA) / 0.7));
  expect(pickSeed([a, b], now, () => threshold - 1e-8)).toBe(a);
  expect(pickSeed([a, b], now, () => threshold + 1e-8)).toBe(b);
});

it("provides bounded list and owner-evidenced mentions only", async () => {
  const list = vi
    .fn()
    .mockResolvedValue(
      Array.from({ length: 60 }, (_, i) =>
        seed(String(i), { topic: i === 1 ? "astronomy" : String(i), notes: "n".repeat(3000) }),
      ),
    );
  const mention = vi.fn().mockResolvedValue(seed("saved"));
  const tools = seedTriageTools(
    [
      { cursor: "owner-1", role: "owner", text: "Interested in astronomy", timestamp: null },
      { cursor: "assistant-1", role: "assistant", text: "astronomy", timestamp: null },
    ],
    { listCuriositySeeds: list, upsertOwnerMention: mention },
  );
  expect(tools).toHaveLength(2);
  const listTool = tools.find((tool) => tool.name === "list_curiosity_seeds")!;
  const mentionTool = tools.find((tool) => tool.name === "mention_curiosity_seed")!;
  const listed = await listTool.execute("call", {}, undefined, undefined);
  const payload = JSON.parse(listed.content[0].type === "text" ? listed.content[0].text : "null");
  expect(payload).toHaveLength(50);
  expect(payload[0].notes.length).toBeLessThanOrEqual(1000);
  await expect(
    mentionTool.execute(
      "call",
      { topic: "astronomy", notes: "n", ownerCursor: "assistant-1", quote: "astronomy" },
      undefined,
      undefined,
    ),
  ).rejects.toThrow();
  await expect(
    mentionTool.execute(
      "call",
      { topic: "astronomy", notes: "n".repeat(1001), ownerCursor: "owner-1", quote: "astronomy" },
      undefined,
      undefined,
    ),
  ).rejects.toThrow();
  await expect(
    mentionTool.execute(
      "call",
      { topic: "astronomy", notes: "n", ownerCursor: "owner-1", quote: "not mentioned" },
      undefined,
      undefined,
    ),
  ).rejects.toThrow();
  await mentionTool.execute(
    "call",
    { topic: "astronomy", notes: "n", ownerCursor: "owner-1", quote: "astronomy", matchedId: "1" },
    undefined,
    undefined,
  );
  expect(mention).toHaveBeenCalledWith({ topic: "astronomy", notes: "n", matchedId: "1" });
});

it("rejects an unrelated topic even when the owner quote is genuine", async () => {
  const mention = vi.fn();
  const [tool] = seedTriageTools([{ cursor: "1", role: "owner", text: "hello", timestamp: null }], {
    listCuriositySeeds: vi.fn().mockResolvedValue([]),
    upsertOwnerMention: mention,
  }).filter((item) => item.name === "mention_curiosity_seed");
  await expect(
    tool.execute(
      "call",
      { topic: "astronomy", notes: "", ownerCursor: "1", quote: "hello" },
      undefined,
      undefined,
    ),
  ).rejects.toThrow();
  expect(mention).not.toHaveBeenCalled();
});

it("rejects an unrelated or unknown matched seed but permits a matching retired seed", async () => {
  const mention = vi.fn().mockResolvedValue(seed("saved"));
  const list = vi
    .fn()
    .mockResolvedValue([
      seed("retired", { topic: "gardening", status: "retired" }),
      seed("matching", { topic: "Astronomy", status: "retired" }),
    ]);
  const [tool] = seedTriageTools(
    [{ cursor: "1", role: "owner", text: "I like astronomy", timestamp: null }],
    { listCuriositySeeds: list, upsertOwnerMention: mention },
  ).filter((item) => item.name === "mention_curiosity_seed");
  const params = { topic: "astronomy", notes: "", ownerCursor: "1", quote: "astronomy" };
  for (const matchedId of ["retired", "unknown"]) {
    await expect(
      tool.execute("call", { ...params, matchedId }, undefined, undefined),
    ).rejects.toThrow();
  }
  expect(mention).not.toHaveBeenCalled();
  await tool.execute("call", { ...params, matchedId: "matching" }, undefined, undefined);
  expect(mention).toHaveBeenCalledWith({ topic: "astronomy", notes: "", matchedId: "matching" });
});

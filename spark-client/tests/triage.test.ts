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
  first_mentioned_at: now.toISOString(),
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

it("exposes one mention tool that records only owner-evidenced mentions", async () => {
  const mention = vi.fn().mockResolvedValue(seed("saved"));
  const tools = seedTriageTools(
    [
      { cursor: "owner-1", role: "owner", text: "Interested in astronomy", timestamp: null },
      { cursor: "assistant-1", role: "assistant", text: "astronomy", timestamp: null },
    ],
    { upsertOwnerMention: mention },
  );
  expect(tools.map((tool) => tool.name)).toEqual(["mention_curiosity_seed"]);
  const [mentionTool] = tools;
  const call = (params: Record<string, unknown>) =>
    mentionTool.execute("call", params, undefined, undefined);

  await expect(
    call({ topic: "astronomy", notes: "n", ownerCursor: "assistant-1", quote: "astronomy" }),
  ).rejects.toThrow();
  await expect(
    call({
      topic: "astronomy",
      notes: "n".repeat(1001),
      ownerCursor: "owner-1",
      quote: "astronomy",
    }),
  ).rejects.toThrow();
  await expect(
    call({ topic: "astronomy", notes: "n", ownerCursor: "owner-1", quote: "not mentioned" }),
  ).rejects.toThrow();
  await expect(
    call({
      topic: "astronomy",
      notes: "n",
      ownerCursor: "owner-1",
      quote: "astronomy",
      matchedId: "1",
    }),
  ).rejects.toThrow();
  expect(mention).not.toHaveBeenCalled();

  await call({ topic: "astronomy", notes: "n", ownerCursor: "owner-1", quote: "astronomy" });
  expect(mention).toHaveBeenCalledWith({ topic: "astronomy", notes: "n" });
});

it("rejects an unrelated topic even when the owner quote is genuine", async () => {
  const mention = vi.fn();
  const [tool] = seedTriageTools([{ cursor: "1", role: "owner", text: "hello", timestamp: null }], {
    upsertOwnerMention: mention,
  });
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

const mentionFrom = (text: string) => {
  const mention = vi.fn().mockResolvedValue(seed("saved"));
  const [tool] = seedTriageTools([{ cursor: "1", role: "owner", text, timestamp: null }], {
    upsertOwnerMention: mention,
  });
  const call = (topic: string, quote = text) =>
    tool.execute("call", { topic, notes: "", ownerCursor: "1", quote }, undefined, undefined);
  return { mention, call };
};

it.each([
  ["a plural name", "I fell down a mechanical keyboard rabbit hole", "mechanical keyboards"],
  ["a reworded name", "why did sequencing DNA get so cheap?", "DNA sequencing"],
  [
    "extra spacing and punctuation",
    "been reading about  sourdough\nstarters",
    "Sourdough starters.",
  ],
  ["a longer name", "I've been into Rust lately", "Rust programming language"],
  ["unspaced script", "我最近在研究量子计算", "量子计算"],
])("accepts %s that the owner's quote grounds", async (_name, text, topic) => {
  const { mention, call } = mentionFrom(text);
  await call(topic);
  expect(mention).toHaveBeenCalledWith({ topic, notes: "" });
});

it.each([
  ["only common words are shared", "tell me about the weather", "the history of astronomy"],
  ["only part of a word matches", "that was a startling result", "star charts"],
  ["only one of two named subjects is quoted", "I've been reading about rust", "Rust Haskell"],
  [
    "the quote does not name its distinctive word: cost",
    "why did sequencing DNA get so cheap?",
    "DNA sequencing costs",
  ],
])("rejects a topic when %s", async (_name, text, topic) => {
  const { mention, call } = mentionFrom(text);
  await expect(call(topic)).rejects.toThrow();
  expect(mention).not.toHaveBeenCalled();
});

it("still requires the quote itself to come from the owner turn", async () => {
  const { mention, call } = mentionFrom("book the dentist");
  await expect(call("mechanical keyboards", "I love my mechanical keyboard")).rejects.toThrow();
  expect(mention).not.toHaveBeenCalled();
});

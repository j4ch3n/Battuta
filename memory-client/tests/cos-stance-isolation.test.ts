import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { afterEach, expect, test, vi } from "vitest";
vi.mock("../projects.ts", () => ({
  loadProjectCatalog: vi.fn(() => Promise.resolve(["mocktest"])),
}));
import cosStance from "../cos-stance.ts";
import memoryClient from "../index.ts";
import type { MemoryClient } from "../mcp-client.ts";
import { ownerCard } from "../owner-card.ts";
import { fakeMemory } from "./fake-memory.ts";
import { NOW, tempDirs, validStance } from "./cos-stance-fixtures.ts";

const temp = tempDirs();
afterEach(() => temp.cleanup());

const replies = {
  memory_profile: { status: "ok", body: "Synthetic owner overview for tests." },
  memory_project_descriptions: { descriptions: { mocktest: "Synthetic prototype" } },
  memory_search: {
    status: "ok",
    sources: { memories: "ok", ephemeral: "ok" },
    project: null,
    results: [],
  },
};
const signal = new AbortController().signal;

type Handler = (event: unknown, ctx: unknown) => unknown;

/** Registers handlers in order, as Pi does, so both extensions can share one runtime. */
function sharedPi() {
  const handlers = new Map<string, Handler[]>();
  const pi = {
    on: (name: string, fn: Handler) => handlers.set(name, [...(handlers.get(name) ?? []), fn]),
    registerTool: () => {},
  } as unknown as ExtensionAPI;
  const ctx = { ui: { setStatus: vi.fn() }, sessionManager: { getSessionId: () => "s1" } };
  return {
    pi,
    ctx,
    fire: async (name: string) => {
      for (const fn of handlers.get(name) ?? []) await fn({}, ctx);
    },
    sections() {
      const sections: Record<string, string> = {};
      for (const fn of handlers.get("before_agent_start") ?? [])
        fn({ messageType: "user", prompt: "", systemPromptOptions: { sections } }, ctx);
      return sections;
    },
    messages(input: unknown[]) {
      return (handlers.get("context_with_system") ?? []).reduce<unknown[]>(
        (messages, fn) =>
          (fn({ messages }, ctx) as { messages?: unknown[] } | undefined)?.messages ?? messages,
        input,
      );
    },
  };
}

test("ownerCard output is byte-identical before and after the stance is loaded", async () => {
  const before = await ownerCard(fakeMemory(replies).client, ["mocktest"], signal);
  const dir = await temp.make();
  await writeFile(join(dir, "stance.json"), JSON.stringify(validStance()));
  vi.stubEnv("AGENT_ROLE", "cos");
  const { pi, ctx, fire } = sharedPi();
  cosStance(
    pi,
    () => dir,
    () => NOW,
  );
  await fire("session_start");
  expect(ctx.ui.setStatus).toHaveBeenLastCalledWith("cos-stance", undefined);
  const after = await ownerCard(fakeMemory(replies).client, ["mocktest"], signal);
  expect(Buffer.from(after)).toEqual(Buffer.from(before));
});

test("the owner card and the stance are separate sections and separate messages", async () => {
  const dir = await temp.make();
  await writeFile(join(dir, "stance.json"), JSON.stringify(validStance()));
  const owner = await ownerCard(fakeMemory(replies).client, ["mocktest"], signal);

  async function run(withStance: boolean) {
    vi.stubEnv("AGENT_ROLE", "cos");
    const shared = sharedPi();
    memoryClient(shared.pi, fakeMemory(replies).client as MemoryClient);
    if (withStance)
      cosStance(
        shared.pi,
        () => dir,
        () => NOW,
      );
    await shared.fire("session_start");
    return shared;
  }

  const alone = await run(false);
  const both = await run(true);
  expect(Object.keys(alone.sections())).toEqual(["owner-profile"]);
  expect(Object.keys(both.sections())).toEqual(["owner-profile", "cos-stance"]);
  expect(both.sections()["cos-stance"]).not.toBe(both.sections()["owner-profile"]);
  // The owner section is unchanged by adding the stance extension.
  expect(both.sections()["owner-profile"]).toBe(alone.sections()["owner-profile"]);
  expect(both.sections()["owner-profile"]).toBe(owner);
  expect(both.sections()["owner-profile"]).not.toContain("CoS working stance");
  expect(both.sections()["cos-stance"]).not.toContain("Synthetic owner overview");

  const user = { role: "user", content: "hi" };
  const withStance = both.messages([user]) as { role: string; content: string }[];
  expect(withStance.map((m) => m.role)).toEqual(["system", "system", "user"]);
  expect(withStance[0].content).toBe(owner);
  expect(withStance[1].content).toContain("# CoS working stance");
  expect(alone.messages([user]).length).toBe(2);
});

test("a corrupt stance leaves the owner card loading normally", async () => {
  const dir = await temp.make();
  await writeFile(join(dir, "stance.json"), "{ broken");
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.stubEnv("AGENT_ROLE", "cos");
  const shared = sharedPi();
  memoryClient(shared.pi, fakeMemory(replies).client as MemoryClient);
  cosStance(
    shared.pi,
    () => dir,
    () => NOW,
  );
  await shared.fire("session_start");
  expect(Object.keys(shared.sections())).toEqual(["owner-profile"]);
  expect(shared.ctx.ui.setStatus).toHaveBeenCalledWith("cos-stance", "CoS stance unavailable");
  expect(shared.ctx.ui.setStatus).toHaveBeenCalledWith("memory-profile", undefined);
});

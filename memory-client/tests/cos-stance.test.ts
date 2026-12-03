import { readFile, readdir, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { afterEach, describe, expect, test, vi } from "vitest";
import cosStance, { STANCE_TOOL } from "../cos-stance.ts";
import type { InferStance } from "../cos-stance-infer.ts";
import { PRECEDENCE_LINE, STANCE_HEADING, renderStance } from "../cos-stance-schema.ts";
import { loadStance, stanceDir, writeStance } from "../cos-stance-store.ts";
import { NOW, fakePi, stanceItem, tempDirs, validStance } from "./cos-stance-fixtures.ts";

const temp = tempDirs();
afterEach(async () => {
  vi.restoreAllMocks();
  await temp.cleanup();
});

/** A CoS extension bound to `dir`, with helpers to fire hooks and read what they inject. */
function setup(dir: string | undefined, now: Date = NOW) {
  vi.stubEnv("AGENT_ROLE", "cos");
  const { pi, handlers, ctx } = fakePi();
  cosStance(
    pi,
    () => dir,
    () => now,
  );
  const section = () => {
    const sections: Record<string, string> = {};
    handlers.get("before_agent_start")!({ systemPromptOptions: { sections } }, ctx);
    return sections;
  };
  return { handlers, ctx, fire: (name: string): unknown => handlers.get(name)!({}, ctx), section };
}

const stancePath = (dir: string) => join(dir, "stance.json");
const writeRaw = (dir: string, text: string) => writeFile(stancePath(dir), text);

describe("absent, corrupt and stale files", () => {
  test("an absent file injects nothing and reports no error", async () => {
    const dir = await temp.make();
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const { fire, section, handlers, ctx } = setup(join(dir, "cos-stance"));
    await fire("session_start");
    expect(section()).toEqual({});
    expect(handlers.get("context_with_system")!({ messages: [] }, ctx)).toBeUndefined();
    expect(ctx.ui.setStatus).toHaveBeenLastCalledWith("cos-stance", undefined);
    expect(error).not.toHaveBeenCalled();
  });

  test("no configured directory behaves as absent", async () => {
    const { fire, section, ctx } = setup(undefined);
    await fire("session_start");
    expect(section()).toEqual({});
    expect(ctx.ui.setStatus).toHaveBeenLastCalledWith("cos-stance", undefined);
  });

  const oversizedRender = () =>
    JSON.stringify({
      ...validStance(),
      core: Array.from({ length: 8 }, (_, i) => ({
        ...stanceItem(`s-${i}`, "x".repeat(200)),
        reason: "y".repeat(200),
      })),
    });
  test.each([
    ["invalid JSON", () => "{ not json"],
    ["a schema failure", () => JSON.stringify({ ...validStance(), extra: 1 })],
    ["an oversized file", () => " ".repeat(70 * 1024)],
    ["a stance whose rendering exceeds the limit", oversizedRender],
  ])(
    "%s injects nothing, reports a bounded status and leaves the file untouched",
    async (_name, content) => {
      const dir = await temp.make();
      const text = content();
      await writeRaw(dir, text);
      const before = {
        bytes: await readFile(stancePath(dir)),
        mtime: (await stat(stancePath(dir))).mtimeMs,
        names: await readdir(dir),
      };
      const error = vi.spyOn(console, "error").mockImplementation(() => {});
      const { fire, section, ctx, handlers } = setup(dir);
      await fire("session_start");
      expect(section()).toEqual({});
      expect(handlers.get("context_with_system")!({ messages: [] }, ctx)).toBeUndefined();
      expect(ctx.ui.setStatus).toHaveBeenLastCalledWith("cos-stance", "CoS stance unavailable");
      expect(error).toHaveBeenCalledTimes(1);
      expect(String(error.mock.calls[0][0]).length).toBeLessThanOrEqual(230);
      expect(await readFile(stancePath(dir))).toEqual(before.bytes);
      expect((await stat(stancePath(dir))).mtimeMs).toBe(before.mtime);
      expect(await readdir(dir)).toEqual(before.names);
    },
  );

  test("a stance last updated 22 days ago shows core only with a dated note", async () => {
    const dir = await temp.make();
    await writeRaw(dir, JSON.stringify(validStance()));
    const { fire, section } = setup(dir, new Date("2026-12-23T06:00:00Z"));
    await fire("session_start");
    const body = section()["cos-stance"];
    expect(body).toContain("(last updated 2026-12-01)");
    expect(body).toContain("Lead with the answer");
    expect(body).not.toContain("Offer two buttons");
    expect(body).not.toContain("Recent");
  });

  test("a recent stance shows core and evolving under the stance heading", async () => {
    const dir = await temp.make();
    await writeRaw(dir, JSON.stringify(validStance()));
    const { fire, section } = setup(dir);
    await fire("session_start");
    const body = section()["cos-stance"];
    expect(body.startsWith(STANCE_HEADING)).toBe(true);
    expect(body).toContain(PRECEDENCE_LINE);
    expect(body).toContain("Offer two buttons");
    expect(body).not.toMatch(/^# Owner/m);
  });
});

describe("role gating", () => {
  test.each([["manager"], ["worker"], [""], ["cos-bot"]])(
    "AGENT_ROLE=%s registers nothing",
    (role) => {
      vi.stubEnv("AGENT_ROLE", role);
      const { pi, handlers, tools } = fakePi();
      cosStance(
        pi,
        () => "/nonexistent",
        () => NOW,
      );
      expect(handlers.size).toBe(0);
      expect(tools.size).toBe(0);
    },
  );

  test("an unset role registers nothing", () => {
    vi.stubEnv("AGENT_ROLE", undefined);
    const { pi, handlers, tools } = fakePi();
    cosStance(pi);
    expect(handlers.size).toBe(0);
    expect(tools.size).toBe(0);
  });

  test("cos registers the four stance hooks and the update tool, nothing else", () => {
    vi.stubEnv("AGENT_ROLE", "cos");
    const { pi, handlers, tools } = fakePi();
    cosStance(
      pi,
      () => undefined,
      () => NOW,
    );
    expect([...handlers.keys()].sort()).toEqual(
      ["before_agent_start", "context_with_system", "session_compact", "session_start"].sort(),
    );
    expect([...tools.keys()]).toEqual([STANCE_TOOL]);
  });
});

describe("cos_stance_update tool", () => {
  const archive = (day: string, conversation: string, text: string) => ({
    entry_id: `${day}-${conversation}`,
    conversation_id: conversation,
    speaker: "owner" as const,
    text,
    timestamp: `${day}T09:00:00Z`,
  });
  const lines = ["2026-11-25", "2026-11-26", "2026-11-27"].map((day, i) =>
    archive(day, `c-${i % 2}`, "that was too long"),
  );
  /** Cites exactly the days and conversations present in the request, as a real model would. */
  const infer: InferStance = ({ lines: safe }) =>
    Promise.resolve([
      {
        statement: "Keep replies short.",
        reason: "Owner asked for shorter replies in separate chats.",
        kind: "conduct",
        source_days: [...new Set(safe.map((l) => l.day))],
        conversation_ids: [...new Set(safe.map((l) => l.conversation))],
      },
    ]);

  function toolSetup(dir: string, source: unknown[] = lines) {
    vi.stubEnv("AGENT_ROLE", "cos");
    const { pi, tools } = fakePi();
    const since: Date[] = [];
    cosStance(
      pi,
      () => dir,
      () => NOW,
      {
        lines: (_sessionDir, from) => {
          since.push(from);
          return Promise.resolve(source as never);
        },
        infer: () => infer,
      },
    );
    const ctx = { sessionManager: { getSessionDir: () => "/sessions" } };
    const run = () =>
      tools.get(STANCE_TOOL)!.execute("id", {}, undefined, undefined, ctx) as Promise<{
        isError: boolean;
        details: { status: string; events?: { event: string }[]; error?: string };
      }>;
    return { run, since };
  }

  test("persists the stance through runStanceUpdate and reports events without text", async () => {
    const dir = join(await temp.make(), "cos-stance");
    const { run, since } = toolSetup(dir);
    const result = await run();
    expect(result.isError).toBe(false);
    expect(result.details.status).toBe("updated");
    expect(result.details.events?.map((e) => e.event)).toEqual(["adopted"]);
    expect(JSON.stringify(result)).not.toContain("Keep replies short");
    const loaded = await loadStance(dir);
    expect(loaded.status === "ok" && loaded.stance.evolving.map((i) => i.statement)).toEqual([
      "Keep replies short.",
    ]);
    expect(since).toHaveLength(1);
    expect(NOW.getTime() - since[0].getTime()).toBeGreaterThan(13 * 86_400_000);
  });

  test("with no usable lines the run is skipped and writes nothing", async () => {
    const dir = join(await temp.make(), "cos-stance");
    const result = await toolSetup(dir, []).run();
    expect(result.details).toEqual({ status: "skipped", events: [] });
    await expect(stat(dir)).rejects.toMatchObject({ code: "ENOENT" });
  });

  test("a corrupt stance aborts with an error and is not overwritten", async () => {
    const dir = await temp.make();
    await writeRaw(dir, "{ broken");
    const result = await toolSetup(dir).run();
    expect(result.isError).toBe(true);
    expect(result.details.status).toBe("failed");
    expect(await readFile(stancePath(dir), "utf8")).toBe("{ broken");
    expect(await readdir(dir)).toEqual(["stance.json"]);
  });

  test("a failing model request is reported as an error and changes nothing", async () => {
    vi.stubEnv("AGENT_ROLE", "cos");
    const dir = join(await temp.make(), "cos-stance");
    const { pi, tools } = fakePi();
    cosStance(
      pi,
      () => dir,
      () => NOW,
      {
        lines: () => Promise.resolve(lines),
        infer: () => () => Promise.reject(new Error("the model request error")),
      },
    );
    const ctx = { sessionManager: { getSessionDir: () => "/sessions" } };
    const result = (await tools.get(STANCE_TOOL)!.execute("id", {}, undefined, undefined, ctx)) as {
      isError: boolean;
      details: { error: string };
    };
    expect(result.isError).toBe(true);
    expect(result.details.error).toBe("the model request error");
    await expect(stat(dir)).rejects.toMatchObject({ code: "ENOENT" });
  });
});

describe("startup loading", () => {
  test.each(["session_start", "session_compact"])(
    "%s reloads the file; a change shows only once the hook fires",
    async (hook) => {
      const dir = await temp.make();
      await writeRaw(dir, JSON.stringify(validStance()));
      const { fire, section } = setup(dir);
      await fire("session_start");
      const first = section()["cos-stance"];
      expect(first).toContain("Lead with the answer");

      const changed = validStance();
      changed.core = [stanceItem("s-009", "Ask one question at a time.")];
      await writeRaw(dir, JSON.stringify(changed));
      expect(section()["cos-stance"]).toBe(first);

      await fire(hook);
      const second = section()["cos-stance"];
      expect(second).toContain("Ask one question at a time.");
      expect(second).not.toContain("Lead with the answer");
    },
  );

  test("a file removed or corrupted after a good load stops being injected at the next reload", async () => {
    const dir = await temp.make();
    await writeRaw(dir, JSON.stringify(validStance()));
    const { fire, section, ctx } = setup(dir);
    await fire("session_start");
    expect(section()["cos-stance"]).toBeDefined();
    await writeRaw(dir, "garbage");
    vi.spyOn(console, "error").mockImplementation(() => {});
    await fire("session_compact");
    expect(section()).toEqual({});
    expect(ctx.ui.setStatus).toHaveBeenLastCalledWith("cos-stance", "CoS stance unavailable");
    await writeRaw(dir, JSON.stringify(validStance()));
    await fire("session_compact");
    expect(section()["cos-stance"]).toBeDefined();
    expect(ctx.ui.setStatus).toHaveBeenLastCalledWith("cos-stance", undefined);
  });

  test("context_with_system adds the stance after the leading system messages", async () => {
    const dir = await temp.make();
    await writeRaw(dir, JSON.stringify(validStance()));
    const { fire, handlers, ctx } = setup(dir);
    await fire("session_start");
    const messages = [
      { role: "system", content: "owner card" },
      { role: "user", content: "hi" },
    ];
    const out = handlers.get("context_with_system")!({ messages }, ctx) as {
      messages: { role: string; content: string }[];
    };
    expect(out.messages.map((m) => m.role)).toEqual(["system", "system", "user"]);
    expect(out.messages[0].content).toBe("owner card");
    expect(out.messages[1].content.startsWith(STANCE_HEADING)).toBe(true);
    const onlySystem = handlers.get("context_with_system")!({ messages: [messages[0]] }, ctx) as {
      messages: unknown[];
    };
    expect(onlySystem.messages).toHaveLength(2);
  });
});

describe("continuity", () => {
  test("a stance written on one run loads identically on the next session start", async () => {
    const dir = await temp.make();
    const stanceHome = join(dir, "cos-stance");
    const written = validStance();
    await writeStance(stanceHome, written);

    const loaded = await loadStance(stanceHome);
    expect(loaded).toEqual({ status: "ok", stance: written });

    const bodies: string[] = [];
    for (let run = 0; run < 2; run++) {
      const { fire, section } = setup(stanceHome);
      await fire("session_start");
      bodies.push(section()["cos-stance"]);
    }
    expect(bodies[0]).toBe(bodies[1]);
    expect(bodies[0]).toBe(renderStance(written, NOW));
  });

  test("stanceDir derives the private directory from the Pi agent home", () => {
    expect(stanceDir({ PI_CODING_AGENT_DIR: "/agent/.pi" })).toBe("/agent/.pi/cos-stance");
    expect(stanceDir({ PI_CODING_AGENT_DIR: "  " })).toBeUndefined();
    expect(stanceDir({})).toBeUndefined();
  });

  test("a missing parent directory is not created by loading", async () => {
    const dir = await temp.make();
    const home = join(dir, "never", "made");
    const { fire } = setup(home);
    await fire("session_start");
    await expect(stat(join(dir, "never"))).rejects.toMatchObject({ code: "ENOENT" });
  });
});

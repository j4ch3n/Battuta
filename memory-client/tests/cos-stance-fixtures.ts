import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { vi } from "vitest";
import type { Stance, StanceItem } from "../cos-stance-schema.ts";

export const NOW = new Date("2026-12-02T00:00:00Z");

export function stanceItem(id: string, statement: string, extra: Partial<StanceItem> = {}) {
  return {
    id,
    statement,
    reason: "Short replies were asked for twice and read faster.",
    first_seen: "2026-11-01",
    adopted_on: "2026-11-10",
    last_confirmed: "2026-11-28",
    evidence_days: 5,
    contradicted_days: [],
    status: "confirmed" as const,
    ...extra,
  };
}

export function validStance(): Stance {
  return {
    schema: "cos-stance/1",
    updated_at: "2026-12-01T05:45:00Z",
    window: { from: "2026-11-17", to: "2026-11-30" },
    core: [stanceItem("s-001", "Lead with the answer, then the reason.")],
    evolving: [
      stanceItem("s-002", "Offer two buttons when a choice is bounded.", { status: "adopted" }),
    ],
  };
}

/** Temp directories removed by `cleanup()`; call it from `afterEach`. */
export function tempDirs() {
  const dirs: string[] = [];
  return {
    async make(prefix = "cos-stance-") {
      const dir = await mkdtemp(join(tmpdir(), prefix));
      dirs.push(dir);
      return dir;
    },
    async cleanup() {
      vi.unstubAllEnvs();
      await Promise.all(dirs.splice(0).map((d) => rm(d, { recursive: true, force: true })));
    },
  };
}

type Handler = (event: unknown, ctx: unknown) => unknown;

export function fakePi() {
  const handlers = new Map<string, Handler>();
  const tools = new Map<string, { execute: (...args: unknown[]) => Promise<unknown> }>();
  const pi = {
    on: (name: string, fn: Handler) => handlers.set(name, fn),
    registerTool: (tool: { name: string; execute: (...args: unknown[]) => Promise<unknown> }) =>
      tools.set(tool.name, tool),
  } as unknown as ExtensionAPI;
  const ctx = { ui: { setStatus: vi.fn() } };
  return { pi, handlers, tools, ctx };
}

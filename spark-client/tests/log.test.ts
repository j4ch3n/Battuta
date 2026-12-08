import { mkdtempSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";
import { sparkLog } from "../log.ts";

let root: string;
beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "spark-log-"));
  process.env.PI_CODING_AGENT_DIR = root;
});
afterEach(() => {
  delete process.env.PI_CODING_AGENT_DIR;
});

it("writes one UTC-dated file per day under the CoS private spark logs", () => {
  sparkLog("trigger_accepted", { mode: "triage" }, new Date("2026-12-08T23:59:00Z"));
  sparkLog("handoff_sent", { seed_id: "seed-1" }, new Date("2026-12-09T00:01:00Z"));
  const dir = join(root, "spark", "logs");
  expect(readdirSync(dir).sort()).toEqual(["spark-2026-12-08.log", "spark-2026-12-09.log"]);
  expect(JSON.parse(readFileSync(join(dir, "spark-2026-12-09.log"), "utf8"))).toEqual({
    ts: "2026-12-09T00:01:00.000Z",
    event: "handoff_sent",
    seed_id: "seed-1",
  });
});

it("removes day files older than thirty days and keeps the thirty-day window", () => {
  const dir = join(root, "spark", "logs");
  sparkLog("boot", {}, new Date("2026-12-08T12:00:00Z"));
  writeFileSync(join(dir, "spark-2026-11-06.log"), "old\n");
  writeFileSync(join(dir, "spark-2026-11-09.log"), "kept\n");
  sparkLog("next_day", {}, new Date("2026-12-09T12:00:00Z"));
  expect(readdirSync(dir)).not.toContain("spark-2026-11-06.log");
  expect(readdirSync(dir)).toContain("spark-2026-11-09.log");
});

import { spawnSync } from "node:child_process";
import { existsSync, promises as fs } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createJiti } from "jiti";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

// Upgrade from the legacy worker layout: run the real bot_setup cleanup on a private home holding the
// stale claude copies, then ask the installed pi-harness-delegate which template a claude run selects.
const repo = fileURLToPath(new URL("../..", import.meta.url));
const botSetup = join(repo, "scripts/bot_setup");
const legacyFixtures = join(botSetup, "tests/fixtures/legacy_claude");
const sharedTemplates = join(repo, "bots/worker-coder/.pi/delegate/templates");
const packageDir =
  process.env.PI_HARNESS_DELEGATE_DIR ??
  join(repo, "bots/worker-coder/.pi/npm/node_modules/pi-harness-delegate");
const installed = existsSync(join(packageDir, "extensions/templates.ts"));

type Loaded = {
  description: string;
  permission: string;
  maxBudgetUsd?: number;
};
type Loader = {
  loadTemplates(cwd: string, harness?: string, trusted?: boolean): Map<string, Loaded>;
};
type Registry = {
  HARNESSES: { claude: { binary: string; buildArgs(opts: object): string[] } };
};

/** The `description:` line of a template file, which tells the legacy copy from the shared one. */
const descriptionOf = async (file: string) =>
  /^description: (.*)$/m.exec(await fs.readFile(file, "utf8"))?.[1] ?? "";

let home: string;
let privateHome: string;

beforeEach(async () => {
  home = await fs.mkdtemp(join(tmpdir(), "fis229-home-"));
  privateHome = join(home, "worker-private");
  vi.stubEnv("HOME", home);
  await fs.mkdir(join(privateHome, ".pi/delegate/templates/claude"), { recursive: true });
  // Pre-FIS-223 layout: the stale claude copies, plus the shared templates setup now writes.
  for (const name of ["implement.md", "plan.md", "research.md", "review.md"]) {
    await fs.copyFile(
      join(legacyFixtures, name),
      join(privateHome, ".pi/delegate/templates/claude", name),
    );
  }
  for (const name of ["implement.md", "plan.md", "review.md"]) {
    await fs.copyFile(
      join(sharedTemplates, name),
      join(privateHome, ".pi/delegate/templates", name),
    );
  }
});

afterEach(async () => {
  vi.unstubAllEnvs();
  await fs.rm(home, { recursive: true, force: true });
});

/** Runs the real cleanup from scripts/bot_setup through uv, using the locked environment. */
function runLegacyCleanup(target: string): string {
  const env = { ...process.env };
  delete env.UV_PROJECT_ENVIRONMENT;
  const script =
    "import sys\nfrom pathlib import Path\nfrom bot_setup.legacy_templates import remove_legacy_claude_templates\n" +
    "result = remove_legacy_claude_templates(Path(sys.argv[1]))\nprint(len(result.removed), result.directory_removed)\n";
  const run = spawnSync(
    "uv",
    ["run", "--locked", "--project", botSetup, "python", "-c", script, target],
    { cwd: repo, env, encoding: "utf8", timeout: 120_000 },
  );
  expect(run.stderr).not.toContain("Traceback");
  expect(run.status, run.stderr).toBe(0);
  return run.stdout.trim();
}

describe.skipIf(!installed)(
  "upgrade from the legacy claude layout (installed pi-harness-delegate)",
  () => {
    test("before cleanup the stale claude implement.md is the selected claude template", async () => {
      const jiti = createJiti(import.meta.url);
      const loader = await jiti.import<Loader>(join(packageDir, "extensions/templates.ts"));
      const selected = loader.loadTemplates(privateHome, "claude", true).get("implement");
      expect(selected?.description).toBe(await descriptionOf(join(legacyFixtures, "implement.md")));
    });

    test("after cleanup the shared implement and plan templates are selected and no --max-budget-usd is passed", async () => {
      expect(runLegacyCleanup(privateHome)).toBe("4 True");
      expect(existsSync(join(privateHome, ".pi/delegate/templates/claude"))).toBe(false);

      const jiti = createJiti(import.meta.url);
      const loader = await jiti.import<Loader>(join(packageDir, "extensions/templates.ts"));
      const registry = await jiti.import<Registry>(
        join(packageDir, "extensions/harnesses/registry.ts"),
      );
      const templates = loader.loadTemplates(privateHome, "claude", true);

      for (const name of ["implement", "plan"]) {
        const selected = templates.get(name);
        expect(selected?.description).toBe(
          await descriptionOf(join(sharedTemplates, `${name}.md`)),
        );
        expect(selected?.maxBudgetUsd).toBeUndefined();
        const args = registry.HARNESSES.claude.buildArgs({
          prompt: "p",
          cwd: privateHome,
          permission: selected?.permission,
          maxBudgetUsd: selected?.maxBudgetUsd,
        });
        expect(args).not.toContain("--max-budget-usd");
      }
    });

    test("a second cleanup on the upgraded home changes nothing", () => {
      runLegacyCleanup(privateHome);
      expect(runLegacyCleanup(privateHome)).toBe("0 False");
    });
  },
);

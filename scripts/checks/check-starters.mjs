import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "../..");
const source = join(root, "artifact-service/src/battuta_artifacts/starters/private-app/api");
const workspace = mkdtempSync(join(tmpdir(), "battuta-starter-"));

function run(args) {
  const result = spawnSync("pnpm", args, { cwd: workspace, stdio: "inherit" });
  if (result.error) throw result.error;
  return result.status ?? 1;
}

try {
  cpSync(source, workspace, {
    recursive: true,
    filter: (path) => !path.split(/[\\/]/).includes("node_modules"),
  });
  for (const args of [
    ["install", "--frozen-lockfile"],
    ["run", "typecheck"],
    ["run", "test"],
  ]) {
    const status = run(args);
    if (status !== 0) process.exit(status);
  }
} finally {
  rmSync(workspace, { recursive: true, force: true });
}

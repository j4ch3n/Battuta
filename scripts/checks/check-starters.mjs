import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const root = resolve(import.meta.dirname, "../..");
const starters = join(root, "artifact-service/src/battuta_artifacts/starters");
const shared = join(root, "artifact-service/src/battuta_artifacts/assets");
const skipNodeModules = (path) => !path.split(/[\\/]/).includes("node_modules");

function run(cwd, args, env = process.env) {
  const result = spawnSync("pnpm", args, { cwd, env, stdio: "inherit" });
  if (result.error) throw result.error;
  return result.status ?? 1;
}

function checkSteps(workspace, steps) {
  for (const args of steps) {
    const status = run(workspace, args);
    if (status !== 0) process.exit(status);
  }
}

const workspace = mkdtempSync(join(tmpdir(), "battuta-starter-"));
try {
  // Private app API starter: install, typecheck and test.
  const api = join(workspace, "private-api");
  cpSync(join(starters, "private-app/api"), api, { recursive: true, filter: skipNodeModules });
  checkSteps(api, [
    ["install", "--frozen-lockfile"],
    ["run", "typecheck"],
    ["run", "test"],
  ]);

  // App starter: install, typecheck, test and build with the shared theme and fonts in place.
  const app = join(workspace, "app");
  cpSync(join(starters, "app"), app, { recursive: true, filter: skipNodeModules });
  cpSync(join(shared, "theme.css"), join(app, "src/theme.css"));
  mkdirSync(join(app, "public"), { recursive: true });
  cpSync(
    join(root, "artifact-service/src/battuta_artifacts/starter/fonts.js"),
    join(app, "public/fonts.js"),
  );
  mkdirSync(join(app, ".battuta"), { recursive: true });
  const cloudflareConfig = join(app, ".battuta/cloudflare.json");
  writeFileSync(
    cloudflareConfig,
    JSON.stringify({ name: "battuta-app-starter-check", workersDev: false, previewUrls: false }),
  );
  checkSteps(app, [
    ["install", "--frozen-lockfile"],
    ["run", "typecheck"],
    ["run", "test"],
  ]);
  const buildEnv = {
    ...process.env,
    BATTUTA_CLOUDFLARE_CONFIG: cloudflareConfig,
    BATTUTA_BASE_PATH: "/artifacts/a/starter/",
  };
  const status = run(app, ["run", "build"], buildEnv);
  if (status !== 0) process.exit(status);
  const shell = join(app, ".cloudflare/output/v1/workers/default/assets/index.html");
  if (!existsSync(shell)) {
    console.error(`Missing app shell: ${shell}`);
    process.exit(1);
  }
} finally {
  rmSync(workspace, { recursive: true, force: true });
}

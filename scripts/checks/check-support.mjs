import { spawnSync } from "node:child_process";
import { realpathSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "../..");
function run(command, args) {
  const result = spawnSync(command, args, {
    cwd: root,
    stdio: "inherit",
    env: { ...process.env, TMPDIR: realpathSync("/tmp"), PYTHONDONTWRITEBYTECODE: "1" },
  });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}

function pythonTests(directory, project) {
  const prefix = ["run", "--project", resolve(root, project), "--locked", "python"];
  run("uv", [...prefix, "-m", "pytest", resolve(root, directory), "-q"]);
}
const groups = {
  scripts: ["scripts/bot_setup", "scripts/packaging"],
  "memory-service": ["memory-service"],
  "studio-service": ["studio-service"],
  "doc-service": ["doc-service"],
  "location-service": ["location-service"],
  "marketing-service": ["marketing-service"],
  "herald-service": ["herald-service"],
  "colab-service": ["colab-service"],
  "artifact-service": ["artifact-service"],
  "project-context-cli": ["project-context-cli"],
  toolkit: ["toolkit/redact"],
};
const selected = process.argv.slice(2);
if (selected.some((name) => !Object.hasOwn(groups, name)))
  throw new Error("Unknown support check group");
// doc-service installs Docling and its model stack, so it runs only when named or selected by changed paths.
const names = selected.length
  ? selected
  : Object.keys(groups).filter((name) => name !== "doc-service");
if (names.includes("scripts")) {
  run("bash", ["-n", "scripts/packaging/release-build.sh", "scripts/bot_setup/run-dev.sh"]);
  run("bash", ["-n", "scripts/setup-memory.sh", "scripts/setup-artifacts.sh"]);
  run("bash", ["-n", "scripts/bot_setup/run-worker.sh"]);
  run("bash", ["-n", "scripts/cloudflare/deploy-worker.sh"]);
  run(process.execPath, ["--test", "scripts/supabase/sync-lifecycle-settings.test.mjs"]);
  run(process.execPath, ["--test", "scripts/checks/check-skill-frontmatter.test.mjs"]);
  run(process.execPath, ["scripts/checks/check-skill-frontmatter.mjs"]);
}
for (const name of names)
  for (const project of groups[name]) pythonTests(`${project}/tests`, project);

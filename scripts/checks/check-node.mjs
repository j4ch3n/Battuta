import { spawnSync } from "node:child_process";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "../..");
const component = process.argv[2];
const worker = "assignment-worker";
// Outside pnpm-workspace.yaml with its own lockfile: installed and run from its own directory.
const standalone = "battuta-caravan";
if (
  ![
    "agent-mail",
    "project-spec",
    "memory-client",
    "spark-client",
    "usage-report",
    "location-client",
    "assignment-watch",
    worker,
    standalone,
  ].includes(component)
)
  throw new Error("Expected a Node component directory");
function run(args, cwd = root) {
  const result = spawnSync("pnpm", args, { cwd, stdio: "inherit" });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}
if (component === standalone) {
  const dir = resolve(root, component);
  run(["install", "--frozen-lockfile", "--ignore-workspace"], dir);
  run(["check"], dir);
  run(["test"], dir);
} else {
  run(["install", "--frozen-lockfile"]);
  run(["exec", "eslint", component, "--max-warnings=0"]);
  run(["--dir", component, "check"]);
  if (component === worker) run(["--dir", component, "test"]);
  run(["--dir", component, "test:coverage"]);
}

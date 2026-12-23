import { promises as fs } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { resolveDelegationCwd, runGit } from "../delegation-cwd.ts";

// Replaces node:child_process for this file only, so no git binary runs. delegation-cwd.ts promisifies
// execFile, so the mock supplies Node's promisified form (util.promisify.custom), which resolves
// { stdout, stderr } as execFile does.
const { gitRun, childProcess } = vi.hoisted(() => {
  type Options = { cwd: string; timeout: number; env: NodeJS.ProcessEnv };
  const gitRun = vi.fn((_file: string, _args: string[], _options: Options) =>
    Promise.resolve({ stdout: "", stderr: "" }),
  );
  return {
    gitRun,
    childProcess: {
      execFile: Object.assign(vi.fn(), { [Symbol.for("nodejs.util.promisify.custom")]: gitRun }),
    },
  };
});
vi.mock("node:child_process", () => childProcess);

const ASSIGNMENT = "0123abcd";
const PARENT_GIT_ENV = {
  GIT_DIR: "/elsewhere/.git",
  GIT_WORK_TREE: "/elsewhere",
  GIT_INDEX_FILE: "/elsewhere/index",
  GIT_COMMON_DIR: "/elsewhere/common",
};
const GIT_COMMANDS = ["init", "config", "commit"];

let home: string;
let projectsRoot: string;
let codeFolder: string;

beforeEach(async () => {
  gitRun.mockClear();
  vi.stubEnv("PATH", "/usr/bin:/bin");
  for (const [name, value] of Object.entries(PARENT_GIT_ENV)) vi.stubEnv(name, value);
  home = await fs.realpath(await fs.mkdtemp(join(tmpdir(), "delegation-git-env-")));
  projectsRoot = join(home, ".battuta", "projects");
  codeFolder = join(projectsRoot, "atlas", "code");
  await fs.mkdir(codeFolder, { recursive: true });
  await fs.writeFile(join(projectsRoot, "atlas", "project.yaml"), "name: atlas\n");
});

afterEach(async () => {
  vi.unstubAllEnvs();
  await fs.rm(home, { recursive: true, force: true });
});

/** Every git call runs in `cwd` with a 10 s timeout, and its environment has PATH but no GIT_ variable. */
function expectSanitizedGitCalls(cwd: string) {
  expect(gitRun).toHaveBeenCalled();
  for (const [file, , options] of gitRun.mock.calls) {
    expect(file).toBe("git");
    expect(options).toMatchObject({ cwd, timeout: 10_000 });
    for (const name of Object.keys(PARENT_GIT_ENV)) expect(options.env).not.toHaveProperty(name);
    expect(options.env.PATH).toBe("/usr/bin:/bin");
  }
}

test("runGit passes git a parent environment without GIT_ variables", async () => {
  gitRun.mockResolvedValueOnce({ stdout: "main\n", stderr: "" });
  expect(await runGit(["branch", "--show-current"], codeFolder)).toBe("main\n");
  expect(gitRun.mock.calls[0][1]).toEqual(["branch", "--show-current"]);
  expectSanitizedGitCalls(codeFolder);
});

test("initializing git checks run in the code folder without GIT_ variables", async () => {
  const { cwd } = await resolveDelegationCwd({
    project: "atlas",
    assignmentId: ASSIGNMENT,
    projectsRoot,
  });
  expect(cwd).toBe(codeFolder);
  const subcommands = gitRun.mock.calls.map(([, args]) =>
    args.find((arg) => GIT_COMMANDS.includes(arg)),
  );
  expect(subcommands).toEqual(GIT_COMMANDS);
  expectSanitizedGitCalls(codeFolder);
});

test("an explicit run folder does not change where the git checks run", async () => {
  const runFolder = join(home, "run");
  await fs.mkdir(runFolder);
  const { cwd } = await resolveDelegationCwd({
    project: "atlas",
    assignmentId: ASSIGNMENT,
    cwd: runFolder,
    projectsRoot,
  });
  expect(cwd).toBe(runFolder);
  expectSanitizedGitCalls(codeFolder);
});
